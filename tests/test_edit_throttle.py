import pytest

from services import edit_throttle


@pytest.fixture
def client(temp_db, monkeypatch):
    import app as flask_app

    flask_app.app.config["TESTING"] = True
    monkeypatch.delenv("SCOUT_INLINE_EDITING_ENABLED", raising=False)
    monkeypatch.delenv("INLINE_EDITING_ENABLED", raising=False)
    monkeypatch.delenv("SCOUT_READ_ONLY", raising=False)
    monkeypatch.delenv("READ_ONLY_MODE", raising=False)
    monkeypatch.delenv("READ_ONLY", raising=False)
    monkeypatch.delenv("SCOUT_INLINE_EDIT_RATE_LIMIT", raising=False)
    monkeypatch.delenv("INLINE_EDIT_RATE_LIMIT", raising=False)
    monkeypatch.delenv("SCOUT_INLINE_EDIT_RATE_WINDOW_SECONDS", raising=False)
    monkeypatch.delenv("SCOUT_INLINE_EDIT_RATE_WINDOW", raising=False)
    monkeypatch.delenv("INLINE_EDIT_RATE_WINDOW_SECONDS", raising=False)
    monkeypatch.setitem(flask_app.app.config, "INLINE_EDITING_ENABLED", None)
    monkeypatch.setitem(flask_app.app.config, "READ_ONLY_MODE", None)
    monkeypatch.setitem(flask_app.app.config, "INLINE_EDIT_RATE_LIMIT_MAX", 3)
    monkeypatch.setitem(
        flask_app.app.config,
        "INLINE_EDIT_RATE_WINDOW_SECONDS",
        60,
    )
    edit_throttle.reset_edit_throttle()
    with flask_app.app.test_client() as test_client:
        yield test_client
    edit_throttle.reset_edit_throttle()


def _configure(monkeypatch, max_requests, window_seconds=60):
    import app as flask_app

    monkeypatch.setitem(
        flask_app.app.config,
        "INLINE_EDIT_RATE_LIMIT_MAX",
        max_requests,
    )
    monkeypatch.setitem(
        flask_app.app.config,
        "INLINE_EDIT_RATE_WINDOW_SECONDS",
        window_seconds,
    )
    edit_throttle.reset_edit_throttle()


def _grant_csrf(test_client, token):
    with test_client.session_transaction() as session:
        session["inline_edit_csrf"] = token
    return token


def _sign_in(test_client, username, token):
    with test_client.session_transaction() as session:
        session["user"] = {
            "username": username,
            "editcount": 0,
            "editcount_site": "wikidata",
        }
        session["inline_edit_csrf"] = token
    return token


def _edit_payload():
    return {
        "qid": "Q42",
        "taskType": "missing_birthdate",
        "changes": {
            "label": "Updated label",
            "action": "Updated action",
            "hint": "Updated hint",
        },
    }


def _post_edit(test_client, token):
    return test_client.post(
        "/api/tasks/edits",
        json=_edit_payload(),
        headers={"X-CSRF-Token": token},
    )


def test_requests_within_threshold_are_saved(client, monkeypatch):
    _configure(monkeypatch, 3)
    token = _grant_csrf(client, "within-threshold-token")

    responses = [_post_edit(client, token) for _ in range(3)]

    assert [response.status_code for response in responses] == [200, 200, 200]
    assert all(
        response.get_json()["status"] == "saved"
        for response in responses
    )
    assert all("Retry-After" not in response.headers for response in responses)


def test_burst_submissions_are_throttled(client, monkeypatch):
    _configure(monkeypatch, 2)
    token = _grant_csrf(client, "burst-token")

    responses = [_post_edit(client, token) for _ in range(3)]

    assert [response.status_code for response in responses] == [200, 200, 429]
    body = responses[-1].get_json()
    assert body["status"] == "rate_limited"
    assert body["code"] == "edit_rate_limited"
    assert "Try again" in body["error"]
    assert body["retryAfter"] > 0
    assert int(responses[-1].headers["Retry-After"]) == body["retryAfter"]


def test_throttling_disabled_when_max_requests_is_zero(client, monkeypatch):
    _configure(monkeypatch, 0)
    token = _grant_csrf(client, "disabled-throttle-token")

    responses = [_post_edit(client, token) for _ in range(5)]

    assert [response.status_code for response in responses] == [200] * 5


def test_environment_configures_edit_threshold(client, monkeypatch):
    import app as flask_app

    monkeypatch.setitem(flask_app.app.config, "INLINE_EDIT_RATE_LIMIT_MAX", None)
    monkeypatch.setitem(
        flask_app.app.config,
        "INLINE_EDIT_RATE_WINDOW_SECONDS",
        None,
    )
    monkeypatch.setenv("SCOUT_INLINE_EDIT_RATE_LIMIT", "2")
    monkeypatch.setenv("SCOUT_INLINE_EDIT_RATE_WINDOW_SECONDS", "60")
    edit_throttle.reset_edit_throttle()
    token = _grant_csrf(client, "env-throttle-token")

    responses = [_post_edit(client, token) for _ in range(3)]

    assert [response.status_code for response in responses] == [200, 200, 429]
    assert responses[-1].get_json()["limit"] == 2


def test_sessions_are_throttled_independently(client, monkeypatch):
    _configure(monkeypatch, 1)
    other_client = client.application.test_client()
    token = _grant_csrf(client, "session-a-token")
    other_token = _grant_csrf(other_client, "session-b-token")

    first = _post_edit(client, token)
    repeated = _post_edit(client, token)
    other_session = _post_edit(other_client, other_token)

    assert first.status_code == 200
    assert repeated.status_code == 429
    assert other_session.status_code == 200


def test_signed_in_user_is_throttled_across_sessions(client, monkeypatch):
    _configure(monkeypatch, 1)
    other_client = client.application.test_client()
    token = _sign_in(client, "Example", "user-session-a-token")
    other_token = _sign_in(other_client, "Example", "user-session-b-token")

    first = _post_edit(client, token)
    other_session = _post_edit(other_client, other_token)

    assert first.status_code == 200
    assert other_session.status_code == 429


def test_throttle_window_is_configurable_and_expires(client, monkeypatch):
    _configure(monkeypatch, 1, 60)
    clock = [1000.0]
    monkeypatch.setattr(edit_throttle, "monotonic", lambda: clock[0])
    token = _grant_csrf(client, "window-token")

    first = _post_edit(client, token)
    clock[0] = 1001.0
    repeated = _post_edit(client, token)
    clock[0] = 1061.0
    after_window = _post_edit(client, token)

    assert first.status_code == 200
    assert repeated.status_code == 429
    assert repeated.get_json()["retryAfter"] == 59
    assert after_window.status_code == 200


def test_invalid_requests_do_not_consume_throttle_budget(client, monkeypatch):
    _configure(monkeypatch, 1)
    token = _grant_csrf(client, "invalid-request-token")

    invalid = client.post(
        "/api/tasks/edits",
        json={**_edit_payload(), "qid": "not-a-qid"},
        headers={"X-CSRF-Token": token},
    )
    missing_csrf = client.post("/api/tasks/edits", json=_edit_payload())
    accepted = _post_edit(client, token)
    repeated = _post_edit(client, token)

    assert invalid.status_code == 400
    assert missing_csrf.status_code == 400
    assert accepted.status_code == 200
    assert repeated.status_code == 429
