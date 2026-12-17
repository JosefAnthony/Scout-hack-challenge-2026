import re
import sqlite3

import pytest

from routes import tasks as tasks_routes
from services import task_edit_service as edit_service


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


def _payload(qid="Q42", expected_label="Original Label"):
    return {
        "qid": qid,
        "taskType": "missing_birthdate",
        "expectedLabel": expected_label,
        "changes": {
            "label": "Updated label",
            "action": "Updated action",
            "hint": "Updated hint",
        },
    }


def _post_edit(client, token, payload=None):
    return client.post(
        "/api/tasks/edits",
        json=payload or _payload(),
        headers={"X-CSRF-Token": token},
    )


class _FailingConnection:
    def __init__(self, error):
        self.error = error
        self.closed = False

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return False

    def execute(self, *args, **kwargs):
        raise self.error

    def close(self):
        self.closed = True


def _fake_row():
    return {
        "id": 7,
        "label": "Original Label",
        "action": "Original action",
        "language": None,
        "resolved_at": None,
    }


def test_prewrite_upstream_failure_is_confirmed_not_applied(client, monkeypatch):
    token = _csrf_token(client)

    def fail_load(*args, **kwargs):
        raise RuntimeError("cache unavailable")

    monkeypatch.setattr(edit_service, "_load_cached_task_row", fail_load)
    response = _post_edit(client, token)

    assert response.status_code == 502
    body = response.get_json()
    assert body["code"] == "upstream_failure"
    assert body["outcome"] == edit_service.OUTCOME_NOT_APPLIED
    assert body["retryable"] is True
    assert "try again" in body["error"].lower()


def test_timeout_during_write_returns_unknown_outcome(client, monkeypatch):
    token = _csrf_token(client)
    monkeypatch.setattr(
        edit_service,
        "_load_cached_task_row",
        lambda qid, task_type: _fake_row(),
    )
    failure = _FailingConnection(TimeoutError("upstream timed out"))
    monkeypatch.setattr(edit_service, "get_connection", lambda: failure)
    response = _post_edit(client, token)

    assert response.status_code == 504
    body = response.get_json()
    assert body["code"] == "upstream_timeout"
    assert body["outcome"] == edit_service.OUTCOME_UNKNOWN
    assert body["retryable"] is False
    assert "timed out" in body["error"].lower()
    assert failure.closed is True


def test_locked_database_timeout_returns_unknown_outcome(client, monkeypatch):
    token = _csrf_token(client)
    monkeypatch.setattr(
        edit_service,
        "_load_cached_task_row",
        lambda qid, task_type: _fake_row(),
    )
    failure = _FailingConnection(
        sqlite3.OperationalError("database is locked (timeout)")
    )
    monkeypatch.setattr(edit_service, "get_connection", lambda: failure)
    response = _post_edit(client, token)

    assert response.status_code == 504
    body = response.get_json()
    assert body["code"] == "upstream_timeout"
    assert body["outcome"] == edit_service.OUTCOME_UNKNOWN
    assert body["retryable"] is False


def test_error_during_write_returns_uncertain_outcome(client, monkeypatch):
    token = _csrf_token(client)
    monkeypatch.setattr(
        edit_service,
        "_load_cached_task_row",
        lambda qid, task_type: _fake_row(),
    )
    failure = _FailingConnection(
        sqlite3.OperationalError("disk I/O error during commit")
    )
    monkeypatch.setattr(edit_service, "get_connection", lambda: failure)
    response = _post_edit(client, token)

    assert response.status_code == 502
    body = response.get_json()
    assert body["code"] == "upstream_outcome_unknown"
    assert body["outcome"] == edit_service.OUTCOME_UNKNOWN
    assert body["retryable"] is False
    assert "confirm" in body["error"].lower()
    assert failure.closed is True


def test_unexpected_route_failure_is_treated_as_uncertain(client, monkeypatch):
    token = _csrf_token(client)

    def unexpected(*args, **kwargs):
        raise RuntimeError("connection dropped after write")

    monkeypatch.setattr(tasks_routes, "apply_inline_edit", unexpected)
    response = _post_edit(client, token)

    assert response.status_code == 502
    body = response.get_json()
    assert body["code"] == "upstream_outcome_unknown"
    assert body["outcome"] == edit_service.OUTCOME_UNKNOWN
    assert body["retryable"] is False
    assert "check the item" in body["error"].lower()


def test_validation_and_conflict_errors_are_confirmed_not_applied(client):
    token = _csrf_token(client)

    validation = client.post(
        "/api/tasks/edits",
        json={
            "qid": "Q42",
            "taskType": "missing_genre",
            "changes": {"label": "Label", "action": "Action", "genre": ""},
        },
        headers={"X-CSRF-Token": token},
    )
    assert validation.status_code == 400
    validation_body = validation.get_json()
    assert validation_body["outcome"] == edit_service.OUTCOME_NOT_APPLIED
    assert validation_body["retryable"] is True

    monkeypatch = pytest.MonkeyPatch()
    try:
        def conflict(*args, **kwargs):
            raise edit_service.InlineEditConflictError(
                "This task changed since you opened it."
            )

        monkeypatch.setattr(tasks_routes, "apply_inline_edit", conflict)
        response = _post_edit(client, token)
    finally:
        monkeypatch.undo()
    assert response.status_code == 409
    body = response.get_json()
    assert body["outcome"] == edit_service.OUTCOME_NOT_APPLIED
    assert body["retryable"] is False


def test_edit_feature_disabled_and_csrf_errors_report_not_applied(client):
    token = _csrf_token(client)
    missing_csrf = client.post("/api/tasks/edits", json=_payload())
    assert missing_csrf.status_code == 400
    csrf_body = missing_csrf.get_json()
    assert csrf_body["code"] == "invalid_csrf"
    assert csrf_body["outcome"] == edit_service.OUTCOME_NOT_APPLIED
    assert csrf_body["retryable"] is False

    disabled = client.post(
        "/api/tasks/edits",
        json=_payload(),
        headers={"X-CSRF-Token": token},
    )
    assert disabled.status_code == 200

    import app as flask_app

    flask_app.app.config["INLINE_EDITING_ENABLED"] = False
    try:
        blocked = _post_edit(client, token)
    finally:
        flask_app.app.config["INLINE_EDITING_ENABLED"] = None
    assert blocked.status_code == 403
    body = blocked.get_json()
    assert body["code"] == "feature_disabled"
    assert body["outcome"] == edit_service.OUTCOME_NOT_APPLIED
    assert body["retryable"] is False
