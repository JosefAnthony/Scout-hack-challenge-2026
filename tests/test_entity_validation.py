import pytest
import requests

import app as flask_app
import services.entity_validation as ev
import utils.wikidata_api as api


class Reply:
    status_code = 200

    def __init__(self, data):
        self.data = data

    def json(self):
        return self.data


@pytest.fixture
def client(monkeypatch):
    ev.clear_cache()
    for name in ("SCOUT_INLINE_EDITING_ENABLED", "SCOUT_READ_ONLY", "READ_ONLY_MODE", "READ_ONLY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setitem(flask_app.app.config, "INLINE_EDITING_ENABLED", None)
    monkeypatch.setitem(flask_app.app.config, "READ_ONLY_MODE", None)
    with flask_app.app.test_client() as test_client:
        with test_client.session_transaction() as session:
            session["inline_edit_csrf"] = "token"
        yield test_client
    ev.clear_cache()


def wikidata(monkeypatch, result):
    """Mock the HTTP call; return the list of calls made."""
    calls = []

    def get(*args, **kwargs):
        calls.append(kwargs["params"]["ids"])
        if isinstance(result, Exception):
            raise result
        return Reply(result)

    monkeypatch.setattr(api.requests, "get", get)
    return calls


def submit(client, value, task_type="missing_genre", field="genre"):
    return client.post(
        "/api/tasks/edits",
        json={"qid": "Q42", "taskType": task_type, "changes": {field: value}},
        headers={"X-CSRF-Token": "token"},
    )


FOUND = {"entities": {"Q5": {"id": "Q5"}}}


@pytest.mark.parametrize("task_type, field", list(ev.ENTITY_FIELDS.items()))
def test_existing_item_is_accepted_and_cached(client, monkeypatch, task_type, field):
    calls = wikidata(monkeypatch, FOUND)
    for value in (" q5 ", "Q5"):
        response = submit(client, value, task_type, field)
        assert response.status_code == 200
    assert calls == ["Q5"]


@pytest.mark.parametrize("data", [
    {"entities": {"Q5": {"id": "Q5", "missing": ""}}},
    {"error": {"code": "no-such-entity"}},
])
@pytest.mark.parametrize("task_type, field", list(ev.ENTITY_FIELDS.items()))
def test_nonexistent_item(client, monkeypatch, data, task_type, field):
    wikidata(monkeypatch, data)
    response = submit(client, "Q5", task_type, field)
    assert response.status_code == 422
    assert response.get_json()["field"] == field
    assert response.get_json()["code"] == "entity_not_found"


@pytest.mark.parametrize("value, code", [
    (None, "entity_required"), ("  ", "entity_required"),
    ("Afrobeats", "entity_invalid_id"), ("Q0", "entity_invalid_id"),
    ("Q5|Q6", "entity_invalid_id"), (["Q5"], "entity_invalid_id"),
])
def test_bad_values_never_reach_wikidata(client, monkeypatch, value, code):
    calls = wikidata(monkeypatch, FOUND)
    response = submit(client, value)
    assert response.status_code == 422
    assert response.get_json()["code"] == code
    assert calls == []


@pytest.mark.parametrize("failure", [
    requests.Timeout(), requests.ConnectionError(),
    {"error": {"code": "maxlag"}}, {},
])
def test_upstream_failure_is_retryable_and_not_cached(client, monkeypatch, failure):
    calls = wikidata(monkeypatch, failure)
    for _ in range(2):
        response = submit(client, "Q5")
        assert response.status_code == 503
        assert response.get_json()["retryable"] is True
        assert "field" not in response.get_json()
    assert len(calls) == 2


def test_merged_item_resolves_to_its_target(monkeypatch):
    ev.clear_cache()
    wikidata(monkeypatch, {"entities": {
        "Q6": {"id": "Q6", "redirects": {"from": "Q5", "to": "Q6"}}}})
    edit = {"taskType": "missing_genre", "changes": {"genre": "Q5"}}
    assert ev.validate_edit_entities(edit)["changes"]["genre"] == "Q6"
    ev.clear_cache()
