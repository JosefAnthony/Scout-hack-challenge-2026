"""Edit workflow for the six inline-editable task types, run fully offline.

``POST /api/tasks/edits`` validates a request but does not yet write to
Wikidata. These tests therefore submit each edit to Scout, then apply the
matching ``wbeditentity`` payload to the mock service.
"""

import json
import urllib.parse

import pytest
import requests

from services.property_catalog import is_gap_open
from tests.mock_wikidata import MockWikidataService
from utils import wikidata_api

QID = "Q1001"
# Q1001 already has a description, so that task type uses another fixture.
NO_DESCRIPTION_QID = "Q1003"


def _claim(property_id, value="example", **extra):
    return {
        "mainsnak": {
            "snaktype": "value",
            "property": property_id,
            "datavalue": {"type": "string", "value": value},
        },
        **extra,
    }


# task type -> (inline editor form values, wbeditentity data)
EDITS = {
    "missing_birthdate": ({}, {"claims": [_claim("P569")]}),
    "missing_genre": ({"genre": "Q1234"}, {"claims": [_claim("P136", "Q1234")]}),
    "missing_description": (
        {"language": "en"},
        {"descriptions": {"en": {"language": "en", "value": "Singer"}}},
    ),
    "missing_reference": (
        {"statement": f"{QID}$P27-1"},
        {"claims": [_claim(
            "P27", "Q1033", id=f"{QID}$P27-1",
            references=[{"snaks": {"P854": []}}],
        )]},
    ),
    "missing_official_website": (
        {}, {"claims": [_claim("P856", "https://example.org")]},
    ),
    "missing_place_of_birth": ({}, {"claims": [_claim("P19", "Q8673")]}),
}


@pytest.fixture(autouse=True)
def network_guard(monkeypatch):
    """Fail any HTTP request that would leave this machine."""
    blocked = []
    real_request = requests.sessions.Session.request

    def guarded_request(self, method, url, *args, **kwargs):
        if urllib.parse.urlparse(str(url)).hostname != "127.0.0.1":
            blocked.append(str(url))
            raise AssertionError(f"External network access blocked: {url}")
        return real_request(self, method, url, *args, **kwargs)

    monkeypatch.setattr(requests.sessions.Session, "request", guarded_request)
    yield blocked
    assert blocked == []


@pytest.fixture
def mock_wikidata(monkeypatch):
    with MockWikidataService() as service:
        for name, value in service.env_overrides().items():
            monkeypatch.setenv(name, value)
        yield service


@pytest.fixture
def client(temp_db, mock_wikidata, monkeypatch):
    import app as flask_app

    monkeypatch.delenv("SCOUT_INLINE_EDITING_ENABLED", raising=False)
    monkeypatch.delenv("SCOUT_READ_ONLY", raising=False)
    monkeypatch.setitem(flask_app.app.config, "TESTING", True)
    with flask_app.app.test_client() as test_client:
        yield test_client


def submit_to_scout(client, task_type, changes, qid=QID):
    client.get("/")
    with client.session_transaction() as session:
        token = session["inline_edit_csrf"]
    return client.post(
        "/api/tasks/edits",
        json={"qid": qid, "taskType": task_type, "changes": changes},
        headers={"X-CSRF-Token": token},
    )


def edit_entity(service, data, baserevid, qid=QID):
    return requests.post(
        service.wikidata_api_url,
        data={
            "action": "wbeditentity",
            "id": qid,
            "data": json.dumps(data),
            "baserevid": baserevid,
            "token": "mock-token",
            "format": "json",
        },
        timeout=5,
    ).json()


def fetch_entity(qid=QID):
    return wikidata_api.get_entities([qid])[qid]


@pytest.mark.parametrize("task_type", sorted(EDITS))
def test_edit_workflow(client, mock_wikidata, task_type):
    changes, data = EDITS[task_type]
    qid = NO_DESCRIPTION_QID if task_type == "missing_description" else QID
    before = fetch_entity(qid)
    assert is_gap_open(task_type, before)

    response = submit_to_scout(client, task_type, changes, qid)
    assert response.status_code == 200
    assert response.get_json() == {
        "status": "saved", "qid": qid, "taskType": task_type,
    }

    result = edit_entity(mock_wikidata, data, before["lastrevid"], qid)
    assert result["success"] == 1
    after = fetch_entity(qid)
    assert not is_gap_open(task_type, after)
    assert after["lastrevid"] == before["lastrevid"] + 1


def test_stale_revision_is_an_edit_conflict(mock_wikidata):
    _, data = EDITS["missing_birthdate"]
    before = fetch_entity()

    body = edit_entity(mock_wikidata, data, before["lastrevid"] - 1)

    assert body["error"]["code"] == "editconflict"
    assert fetch_entity() == before


@pytest.mark.parametrize("error", ["conflict", "api_error", "http_500", "http_503"])
def test_failed_edit_leaves_entity_unchanged(mock_wikidata, error):
    _, data = EDITS["missing_birthdate"]
    before = fetch_entity()
    mock_wikidata.fail_next("wbeditentity", error)

    body = edit_entity(mock_wikidata, data, before["lastrevid"])

    assert "error" in body
    assert fetch_entity() == before


@pytest.mark.parametrize("error", ["http_500", "http_503"])
def test_upstream_error_reaches_scout_as_bad_gateway(
        client, mock_wikidata, monkeypatch, error):
    monkeypatch.setattr(wikidata_api.time, "sleep", lambda seconds: None)
    mock_wikidata.fail_next("wbgetentities", error, times=3)

    response = client.get(f"/api/tasks/entities/{QID}")

    assert response.status_code == 502
