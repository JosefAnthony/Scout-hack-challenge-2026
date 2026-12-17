import json
import re

import pytest

from routes import tasks as tasks_routes
from services.property_catalog import property_task_types
from services.task_edit_service import (
    EDIT_ERROR_CODES,
    EDIT_ERROR_TRANSLATION_KEYS,
    EDIT_FIELD_ERROR_CODES,
    EDIT_FIELD_ERROR_TRANSLATION_KEYS,
    InlineEditAlreadyResolvedError,
    InlineEditConflictError,
    InlineEditUpstreamError,
)
from services.translations import (
    DEFAULT_FALLBACK_MESSAGE,
    TRANSLATION_CATALOGS,
    translate_message,
    translation_bundles,
)


@pytest.fixture
def client(temp_db, monkeypatch):
    import app as flask_app

    flask_app.app.config["TESTING"] = True
    monkeypatch.delenv("SCOUT_INLINE_EDITING_ENABLED", raising=False)
    monkeypatch.delenv("INLINE_EDITING_ENABLED", raising=False)
    monkeypatch.delenv("SCOUT_READ_ONLY", raising=False)
    monkeypatch.delenv("READ_ONLY_MODE", raising=False)
    monkeypatch.delenv("READ_ONLY", raising=False)
    monkeypatch.setitem(flask_app.app.config, "INLINE_EDITING_ENABLED", None)
    monkeypatch.setitem(flask_app.app.config, "READ_ONLY_MODE", None)
    with flask_app.app.test_client() as test_client:
        yield test_client


def _csrf_token(client):
    response = client.get("/")
    assert response.status_code == 200
    match = re.search(
        r'<meta name="csrf-token" content="([^"]+)"',
        response.get_data(as_text=True),
    )
    assert match
    return match.group(1)


def _payload(task_type="missing_birthdate"):
    return {
        "qid": "Q42",
        "taskType": task_type,
        "changes": {
            "label": "Updated label",
            "action": "Updated action",
            "hint": "Updated hint",
        },
    }


def test_english_catalog_covers_documented_error_and_success_keys():
    catalog = TRANSLATION_CATALOGS["en"]
    for code, key in EDIT_ERROR_TRANSLATION_KEYS.items():
        assert code in EDIT_ERROR_CODES
        assert key in catalog, f"Missing translation for error code {code}"
        assert catalog[key].strip()
    for code, key in EDIT_FIELD_ERROR_TRANSLATION_KEYS.items():
        assert code in EDIT_FIELD_ERROR_CODES
        assert key in catalog, f"Missing translation for field code {code}"
        assert catalog[key].strip()
    for task_type in property_task_types():
        key = f"success.{task_type}"
        assert key in catalog, f"Missing success translation for {task_type}"
        assert "{qid}" in catalog[key]
    for key in (
        "errors.fallback",
        "errors.validation_summary",
        "field_errors.fallback",
        "field_errors.fallback_labeled",
        "guidance.verify_item",
        "guidance.close_reopen",
        "actions.reload",
        "actions.check_item",
    ):
        assert catalog.get(key)


def test_translation_bundles_are_json_serializable_copies():
    bundles = translation_bundles()
    assert json.loads(json.dumps(bundles)) == bundles
    bundles["en"]["errors.conflict"] = "mutated"
    assert (
        TRANSLATION_CATALOGS["en"]["errors.conflict"]
        != "mutated"
    )


def test_translate_message_fallback_chain_and_interpolation():
    en = TRANSLATION_CATALOGS["en"]
    assert translate_message("errors.conflict") == en["errors.conflict"]
    assert translate_message("errors.conflict", "fr") == en["errors.conflict"]
    assert translate_message("success.missing_birthdate", params={"qid": "Q42"}) == (
        "Date of birth task guidance saved for Q42."
    )
    assert translate_message("unknown.translation.key") == en["errors.fallback"]
    assert translate_message("unknown.translation.key", "fr") == (
        en["errors.fallback"]
    )
    assert DEFAULT_FALLBACK_MESSAGE


def test_edit_routes_load_localization_catalogs_and_fallback(monkeypatch):
    import app as flask_app

    flask_app.app.config["TESTING"] = True
    with flask_app.app.test_client() as test_client:
        for path in ("/", "/tasks/Q42/missing_description"):
            response = test_client.get(path)
            assert response.status_code == 200
            html = response.get_data(as_text=True)
            assert '<script src="/static/i18n.js"></script>' in html
            assert "window.SCOUT_I18N_CATALOGS" in html
            assert "window.SCOUT_I18N_DEFAULT_LOCALE" in html


def test_validation_responses_include_field_error_codes_with_translations(
    client,
):
    token = _csrf_token(client)
    catalog = TRANSLATION_CATALOGS["en"]
    for task_type in property_task_types():
        response = client.post(
            "/api/tasks/edits",
            json={"qid": "Q42", "taskType": task_type, "changes": {}},
            headers={"X-CSRF-Token": token},
        )
        assert response.status_code == 400
        body = response.get_json()
        assert body["code"] == "validation_error"
        codes = body["fieldErrorCodes"]
        expected = {"label": "label_required", "action": "action_required"}
        if task_type == "missing_genre":
            expected["genre"] = "genre_required"
        if task_type == "missing_reference":
            expected["statement"] = "statement_required"
        for field, expected_code in expected.items():
            assert codes[field] == expected_code
            assert expected_code in EDIT_FIELD_ERROR_CODES
            assert EDIT_FIELD_ERROR_TRANSLATION_KEYS[expected_code] in catalog


def test_edit_route_returns_documented_error_codes(client, monkeypatch):
    token = _csrf_token(client)

    invalid_json = client.post(
        "/api/tasks/edits",
        data="{",
        content_type="application/json",
        headers={"X-CSRF-Token": token},
    )
    assert invalid_json.status_code == 400
    assert invalid_json.get_json()["code"] == "invalid_request"

    missing_csrf = client.post("/api/tasks/edits", json=_payload())
    assert missing_csrf.status_code == 400
    assert missing_csrf.get_json()["code"] == "invalid_csrf"

    for error_class, expected_status in (
        (InlineEditConflictError, 409),
        (InlineEditAlreadyResolvedError, 409),
        (InlineEditUpstreamError, 502),
    ):
        def raise_error(*args, _error_class=error_class, **kwargs):
            raise _error_class("Raw server detail that clients must not show.")

        monkeypatch.setattr(tasks_routes, "apply_inline_edit", raise_error)
        response = client.post(
            "/api/tasks/edits",
            json=_payload(),
            headers={"X-CSRF-Token": token},
        )
        assert response.status_code == expected_status
        code = response.get_json()["code"]
        assert code in EDIT_ERROR_CODES
        assert EDIT_ERROR_TRANSLATION_KEYS[code] in TRANSLATION_CATALOGS["en"]


def test_edit_route_disabled_and_read_only_codes(client, monkeypatch):
    token = _csrf_token(client)

    monkeypatch.setenv("SCOUT_INLINE_EDITING_ENABLED", "0")
    disabled = client.post(
        "/api/tasks/edits",
        json=_payload(),
        headers={"X-CSRF-Token": token},
    )
    assert disabled.status_code == 403
    assert disabled.get_json()["code"] == "feature_disabled"
    assert (
        EDIT_ERROR_TRANSLATION_KEYS["feature_disabled"]
        in TRANSLATION_CATALOGS["en"]
    )
    monkeypatch.delenv("SCOUT_INLINE_EDITING_ENABLED")

    monkeypatch.setenv("SCOUT_READ_ONLY", "1")
    read_only = client.post(
        "/api/tasks/edits",
        json=_payload(),
        headers={"X-CSRF-Token": token},
    )
    assert read_only.status_code == 403
    assert read_only.get_json()["code"] == "read_only_mode"
    assert (
        EDIT_ERROR_TRANSLATION_KEYS["read_only_mode"]
        in TRANSLATION_CATALOGS["en"]
    )
