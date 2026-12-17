import re

import pytest

from routes import tasks as task_routes
from services import validation_service
from services.feature_flags import (
    inline_editing_available,
    inline_editing_enabled,
    read_only_mode,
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


def _edit_payload(qid="Q42", task_type="missing_birthdate", **extra):
    payload = {
        "qid": qid,
        "taskType": task_type,
        "changes": {
            "label": "Updated label",
            "action": "Updated action",
            "hint": "Updated hint",
        },
    }
    payload.update(extra)
    return payload


def _csrf_token_from_home(client):
    response = client.get("/")
    assert response.status_code == 200
    match = re.search(
        r'<meta name="csrf-token" content="([^"]+)"',
        response.get_data(as_text=True),
    )
    assert match
    with client.session_transaction() as session:
        assert session["inline_edit_csrf"] == match.group(1)
    return match.group(1)


def test_inline_edit_rejects_missing_csrf_token(client):
    missing = client.post("/api/tasks/edits", json=_edit_payload())

    assert missing.status_code == 400
    assert "CSRF" in missing.get_json()["error"]

    token = _csrf_token_from_home(client)
    accepted = client.post(
        "/api/tasks/edits",
        json=_edit_payload(),
        headers={"X-CSRF-Token": token},
    )

    assert accepted.status_code == 200
    assert accepted.get_json() == {
        "status": "saved",
        "qid": "Q42",
        "taskType": "missing_birthdate",
    }


def test_inline_edit_rejects_invalid_csrf_token(client):
    token = _csrf_token_from_home(client)

    wrong_header = client.post(
        "/api/tasks/edits",
        json=_edit_payload(),
        headers={"X-CSRF-Token": "wrong-token"},
    )
    assert wrong_header.status_code == 400
    assert "CSRF" in wrong_header.get_json()["error"]

    wrong_body = client.post(
        "/api/tasks/edits",
        json={**_edit_payload(), "csrfToken": f"{token}-tampered"},
    )
    assert wrong_body.status_code == 400
    assert "CSRF" in wrong_body.get_json()["error"]

    other_client = client.application.test_client()
    other_token = _csrf_token_from_home(other_client)
    cross_session = client.post(
        "/api/tasks/edits",
        json=_edit_payload(),
        headers={"X-CSRF-Token": other_token},
    )
    assert cross_session.status_code == 400

    accepted = client.post(
        "/api/tasks/edits",
        json={**_edit_payload(), "csrfToken": token},
    )
    assert accepted.status_code == 200


def test_inline_editing_feature_flag_disabled_hides_actions_and_refuses_writes(
    client,
    monkeypatch,
):
    token = _csrf_token_from_home(client)
    monkeypatch.setenv("SCOUT_INLINE_EDITING_ENABLED", "0")

    assert inline_editing_enabled() is False
    assert inline_editing_available() is False

    home = client.get("/")
    home_html = home.get_data(as_text=True)
    assert "const INLINE_EDITING_AVAILABLE = false;" in home_html
    assert 'data-inline-editing-enabled="false"' in home_html

    detail = client.get("/tasks/Q42/missing_birthdate")
    detail_html = detail.get_data(as_text=True)
    assert "data-task-detail-edit" not in detail_html
    assert 'data-inline-editing-enabled="false"' in detail_html

    refused = client.post(
        "/api/tasks/edits",
        json=_edit_payload(),
        headers={"X-CSRF-Token": token},
    )
    assert refused.status_code == 403
    assert refused.get_json() == {"error": "Inline editing is disabled."}

    monkeypatch.setattr(task_routes, "run_query", lambda query: [
        {"item": {"value": "http://www.wikidata.org/entity/Q1"}},
    ])
    monkeypatch.setattr(
        validation_service,
        "get_entities",
        lambda qids, **_: {
            qid: {
                "claims": {},
                "labels": {"en": {"value": "Example item"}},
            }
            for qid in qids
        },
    )
    validation_service.clear_memo()
    discovery = client.get(
        "/api/tasks/?country=nigeria&topic=musicians&type=missing_birthdate"
    )
    assert discovery.status_code == 200
    assert discovery.get_json()["tasks"]


def test_inline_editing_enabled_via_config_shows_actions_and_accepts_writes(
    client,
    monkeypatch,
):
    import app as flask_app

    monkeypatch.setenv("SCOUT_INLINE_EDITING_ENABLED", "0")
    monkeypatch.setitem(flask_app.app.config, "INLINE_EDITING_ENABLED", True)

    token = _csrf_token_from_home(client)
    home_html = client.get("/").get_data(as_text=True)
    assert "const INLINE_EDITING_AVAILABLE = true;" in home_html
    assert 'data-inline-editing-enabled="true"' in home_html

    detail_html = client.get("/tasks/Q42/missing_birthdate").get_data(
        as_text=True
    )
    assert "data-task-detail-edit" in detail_html
    assert 'data-inline-editing-enabled="true"' in detail_html

    accepted = client.post(
        "/api/tasks/edits",
        json=_edit_payload(),
        headers={"X-CSRF-Token": token},
    )
    assert accepted.status_code == 200
    assert accepted.get_json()["status"] == "saved"


def test_read_only_mode_hides_actions_and_refuses_inline_edit_writes(
    client,
    monkeypatch,
):
    token = _csrf_token_from_home(client)
    monkeypatch.setenv("SCOUT_READ_ONLY", "1")

    assert read_only_mode() is True
    assert inline_editing_available() is False

    home = client.get("/")
    assert home.status_code == 200
    assert "const INLINE_EDITING_AVAILABLE = false;" in home.get_data(
        as_text=True
    )

    detail = client.get("/tasks/Q42/missing_birthdate")
    assert detail.status_code == 200
    assert "data-task-detail-edit" not in detail.get_data(as_text=True)

    refused = client.post(
        "/api/tasks/edits",
        json=_edit_payload(),
        headers={"X-CSRF-Token": token},
    )
    assert refused.status_code == 403
    assert "read-only" in refused.get_json()["error"].lower()

    without_csrf = client.post("/api/tasks/edits", json=_edit_payload())
    assert without_csrf.status_code == 403


def test_inline_edit_requires_valid_request_shape_after_csrf_check(client):
    token = _csrf_token_from_home(client)

    invalid_qid = client.post(
        "/api/tasks/edits",
        json=_edit_payload(qid="not-a-qid"),
        headers={"X-CSRF-Token": token},
    )
    assert invalid_qid.status_code == 400
    assert "qid" in invalid_qid.get_json()["error"].lower()

    invalid_type = client.post(
        "/api/tasks/edits",
        json=_edit_payload(task_type="bad task type"),
        headers={"X-CSRF-Token": token},
    )
    assert invalid_type.status_code == 400
    assert "tasktype" in invalid_type.get_json()["error"].lower()
