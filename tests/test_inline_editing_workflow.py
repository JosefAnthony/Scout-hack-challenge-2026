import re

import pytest

from routes import tasks as tasks_routes
from services import validation_service
from services.cache_service import (
    get_cached_tasks,
    mark_resolved,
    save_tasks,
)
from services.country_service import resolve_country
from services.property_catalog import property_task_types
from services.task_edit_service import (
    InlineEditUpstreamError,
    InlineEditValidationError,
    validate_inline_edit_request,
)
from services.task_search import search_tasks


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


@pytest.fixture
def mock_wikidata(monkeypatch):
    from tests.mock_wikidata import MockWikidataService

    service = MockWikidataService().start()
    for name, value in service.env_overrides().items():
        monkeypatch.setenv(name, value)
    validation_service.clear_memo()
    try:
        yield service
    finally:
        service.stop()
        validation_service.clear_memo()


def _csrf_token(client):
    response = client.get("/")
    assert response.status_code == 200
    match = re.search(
        r'<meta name="csrf-token" content="([^"]+)"',
        response.get_data(as_text=True),
    )
    assert match
    return match.group(1)


def _common_changes():
    return {
        "label": "Updated label",
        "action": "Updated action",
        "hint": "Updated hint",
    }


def _valid_changes(task_type):
    changes = _common_changes()
    if task_type == "missing_genre":
        changes["genre"] = "Afrobeats"
    elif task_type == "missing_description":
        changes["language"] = "fr"
    elif task_type == "missing_reference":
        changes["statement"] = "Q401$statement-1"
    return changes


def _edit_payload(task_type="missing_birthdate", **overrides):
    payload = {
        "qid": "Q42",
        "taskType": task_type,
        "changes": _valid_changes(task_type),
    }
    payload.update(overrides)
    return payload


def _post_edit(client, token, payload):
    return client.post(
        "/api/tasks/edits",
        json=payload,
        headers={"X-CSRF-Token": token},
    )


def _cached_task(
    qid="Q42",
    task_type="missing_birthdate",
    label="Original Label",
    action="Original action",
):
    task = {
        "qid": qid,
        "label": label,
        "country": "Nigeria",
        "topic": "musicians",
        "taskType": task_type,
        "message": "Missing data",
        "action": action,
        "property": "Test property",
        "wikidataUrl": f"https://www.wikidata.org/wiki/{qid}",
        "difficulty": "beginner",
        "hint": "Original hint",
        "fetchedAt": None,
    }
    if task_type == "missing_description":
        task["language"] = "en"
    return task


def test_payload_validation_rules_accept_all_supported_task_types():
    for task_type in property_task_types():
        edit = validate_inline_edit_request(_edit_payload(task_type))
        assert edit["qid"] == "Q42"
        assert edit["taskType"] == task_type
        assert edit["changes"]["label"] == "Updated label"
        assert edit["changes"]["action"] == "Updated action"


@pytest.mark.parametrize("task_type", property_task_types())
def test_edit_route_reports_required_field_errors_for_each_task_type(
    client,
    task_type,
):
    token = _csrf_token(client)
    response = _post_edit(
        client,
        token,
        {"qid": "Q42", "taskType": task_type, "changes": {}},
    )

    assert response.status_code == 400
    body = response.get_json()
    assert body["code"] == "validation_error"
    field_errors = body["fieldErrors"]
    assert "label" in field_errors
    assert "action" in field_errors
    if task_type == "missing_genre":
        assert "genre" in field_errors
    if task_type == "missing_reference":
        assert "statement" in field_errors


@pytest.mark.parametrize("task_type", property_task_types())
def test_edit_route_accepts_valid_payload_for_each_supported_task_type(
    client,
    task_type,
):
    token = _csrf_token(client)
    response = _post_edit(client, token, _edit_payload(task_type))

    assert response.status_code == 200
    assert response.get_json() == {
        "status": "saved",
        "qid": "Q42",
        "taskType": task_type,
    }


def test_validation_rejects_blank_common_fields_and_non_text_values():
    with pytest.raises(InlineEditValidationError) as exc_info:
        validate_inline_edit_request({
            "qid": "Q42",
            "taskType": "missing_birthdate",
            "changes": {
                "label": "   ",
                "action": ["not", "text"],
                "hint": {"unexpected": True},
            },
        })

    errors = exc_info.value.field_errors
    assert errors["label"] == "Task label is required."
    assert errors["action"] == "What to do must be text."
    assert errors["hint"] == "Where to look must be text."


def test_missing_genre_validation_accepts_one_value_and_rejects_multiple():
    edit = validate_inline_edit_request(_edit_payload("missing_genre"))
    assert edit["changes"]["genre"] == "Afrobeats"

    for invalid_genre in (None, "", "   ", ["Afrobeats", "Highlife"]):
        changes = _common_changes()
        changes["genre"] = invalid_genre
        with pytest.raises(InlineEditValidationError) as exc_info:
            validate_inline_edit_request({
                "qid": "Q42",
                "taskType": "missing_genre",
                "changes": changes,
            })
        assert exc_info.value.field_errors == {
            "genre": "Enter one genre value."
        }

    changes = _valid_changes("missing_genre")
    changes["genres"] = ["Afrobeats", "Highlife"]
    with pytest.raises(InlineEditValidationError) as exc_info:
        validate_inline_edit_request({
            "qid": "Q42",
            "taskType": "missing_genre",
            "changes": changes,
        })
    assert "genre" in exc_info.value.field_errors


@pytest.mark.parametrize("language", ["en", "fr", "zh-hans", "es-419", None])
def test_missing_description_validation_accepts_supported_language_codes(
    language,
):
    changes = _valid_changes("missing_description")
    changes["language"] = language
    edit = validate_inline_edit_request({
        "qid": "Q42",
        "taskType": "missing_description",
        "changes": changes,
    })
    assert edit["changes"]["language"] == language


@pytest.mark.parametrize(
    "language",
    ["", "   ", "not a language", "en_US", ["fr"], 123],
)
def test_missing_description_validation_rejects_invalid_language(language):
    changes = _valid_changes("missing_description")
    changes["language"] = language
    with pytest.raises(InlineEditValidationError) as exc_info:
        validate_inline_edit_request({
            "qid": "Q42",
            "taskType": "missing_description",
            "changes": changes,
        })
    assert exc_info.value.field_errors == {
        "language": "Choose a valid description language."
    }


def test_missing_description_validation_allows_omitted_language():
    changes = _valid_changes("missing_description")
    del changes["language"]
    edit = validate_inline_edit_request({
        "qid": "Q42",
        "taskType": "missing_description",
        "changes": changes,
    })
    assert edit["changes"].get("language") is None


def test_missing_reference_validation_requires_statement():
    edit = validate_inline_edit_request(_edit_payload("missing_reference"))
    assert edit["changes"]["statement"] == "Q401$statement-1"

    for invalid_statement in (None, "", "   ", 42, ["Q401$statement-1"]):
        changes = _valid_changes("missing_reference")
        changes["statement"] = invalid_statement
        with pytest.raises(InlineEditValidationError) as exc_info:
            validate_inline_edit_request({
                "qid": "Q42",
                "taskType": "missing_reference",
                "changes": changes,
            })
        assert exc_info.value.field_errors == {
            "statement": "Select a statement to reference."
        }


def test_validation_rejects_invalid_request_shape_and_expected_label():
    with pytest.raises(InlineEditValidationError) as exc_info:
        validate_inline_edit_request({
            "qid": "not-a-qid",
            "taskType": "missing_birthdate",
            "changes": _common_changes(),
        })
    assert "qid" in exc_info.value.field_errors

    with pytest.raises(InlineEditValidationError) as exc_info:
        validate_inline_edit_request({
            "qid": "Q42",
            "taskType": "bad task type",
            "changes": _common_changes(),
        })
    assert "taskType" in exc_info.value.field_errors

    with pytest.raises(InlineEditValidationError) as exc_info:
        validate_inline_edit_request({
            "qid": "Q42",
            "taskType": "missing_birthdate",
            "changes": ["not", "a", "mapping"],
        })
    assert "changes" in exc_info.value.field_errors

    with pytest.raises(InlineEditValidationError) as exc_info:
        validate_inline_edit_request({
            "qid": "Q42",
            "taskType": "missing_birthdate",
            "changes": _common_changes(),
            "expectedLabel": ["wrong"],
        })
    assert "expectedLabel" in exc_info.value.field_errors


def test_edit_route_conflict_and_successful_update_of_cached_task(client):
    save_tasks([_cached_task()])
    token = _csrf_token(client)
    changes = {
        "label": "Updated Label",
        "action": "Updated action",
        "hint": "Updated hint",
    }

    conflict = _post_edit(
        client,
        token,
        {
            "qid": "Q42",
            "taskType": "missing_birthdate",
            "expectedLabel": "Stale Label",
            "changes": changes,
        },
    )
    assert conflict.status_code == 409
    conflict_body = conflict.get_json()
    assert conflict_body["code"] == "conflict"
    assert "changed" in conflict_body["error"].lower()
    cached = get_cached_tasks("Nigeria", "musicians", "missing_birthdate")
    assert cached[0]["label"] == "Original Label"

    success = _post_edit(
        client,
        token,
        {
            "qid": "Q42",
            "taskType": "missing_birthdate",
            "expectedLabel": "Original Label",
            "changes": changes,
        },
    )
    assert success.status_code == 200
    assert success.get_json()["status"] == "saved"
    cached = get_cached_tasks("Nigeria", "musicians", "missing_birthdate")
    assert cached[0]["label"] == "Updated Label"
    assert cached[0]["action"] == "Updated action"


def test_edit_route_reports_already_resolved_task(client):
    save_tasks([_cached_task(qid="Q43")])
    mark_resolved([("Q43", "missing_birthdate")])
    token = _csrf_token(client)

    response = _post_edit(
        client,
        token,
        {
            "qid": "Q43",
            "taskType": "missing_birthdate",
            "expectedLabel": "Original Label",
            "changes": _common_changes(),
        },
    )

    assert response.status_code == 409
    body = response.get_json()
    assert body["code"] == "already_resolved"
    assert "already been resolved" in body["error"].lower()
    cached = get_cached_tasks("Nigeria", "musicians", "missing_birthdate")
    assert cached[0]["label"] == "Original Label"


def test_edit_route_maps_upstream_failures_to_502(client, monkeypatch):
    save_tasks([_cached_task(qid="Q44")])
    token = _csrf_token(client)

    def failing_apply(*args, **kwargs):
        raise InlineEditUpstreamError("Cache storage unavailable.")

    monkeypatch.setattr(tasks_routes, "apply_inline_edit", failing_apply)
    response = _post_edit(
        client,
        token,
        {
            "qid": "Q44",
            "taskType": "missing_birthdate",
            "expectedLabel": "Original Label",
            "changes": _common_changes(),
        },
    )
    assert response.status_code == 502
    body = response.get_json()
    assert body["code"] == "upstream_failure"
    assert "Cache storage unavailable." in body["error"]

    def unexpected_error(*args, **kwargs):
        raise RuntimeError("database offline")

    monkeypatch.setattr(tasks_routes, "apply_inline_edit", unexpected_error)
    generic_response = _post_edit(
        client,
        token,
        {
            "qid": "Q44",
            "taskType": "missing_birthdate",
            "expectedLabel": "Original Label",
            "changes": _common_changes(),
        },
    )
    assert generic_response.status_code == 502
    generic_body = generic_response.get_json()
    assert generic_body["code"] == "upstream_outcome_unknown"
    assert generic_body["outcome"] == "unknown"
    assert generic_body["retryable"] is False
    assert "check the item" in generic_body["error"].lower()
    cached = get_cached_tasks("Nigeria", "musicians", "missing_birthdate")
    assert cached[0]["label"] == "Original Label"


def test_edit_route_accepts_task_from_mock_wikidata_fixture(
    client,
    temp_db,
    mock_wikidata,
):
    tasks = search_tasks(
        resolve_country("nigeria"),
        "musicians",
        "missing_birthdate",
        20,
    )
    assert [task["qid"] for task in tasks] == ["Q1001"]
    task = tasks[0]
    assert task["label"] == "Ada Example"
    assert [entry["endpoint"] for entry in mock_wikidata.requests] == [
        "wdqs",
        "wbgetentities",
    ]

    token = _csrf_token(client)
    response = _post_edit(
        client,
        token,
        {
            "qid": task["qid"],
            "taskType": task["taskType"],
            "expectedLabel": task["label"],
            "changes": {
                "label": "Ada Example Updated",
                "action": "Add a sourced birth date",
                "hint": "Use reliable biographies.",
            },
        },
    )

    assert response.status_code == 200
    assert response.get_json() == {
        "status": "saved",
        "qid": "Q1001",
        "taskType": "missing_birthdate",
    }
