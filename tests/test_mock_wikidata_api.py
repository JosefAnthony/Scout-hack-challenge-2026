import pytest
import requests

try:
    from tests.mock_wikidata import MockWikidataService
except ImportError:
    from mock_wikidata import MockWikidataService

ENTITY = {
    "id": "Q999001",
    "lastrevid": 100,
    "modified": "2026-01-01T00:00:00Z",
    "labels": {"en": {"language": "en", "value": "Test Musician"}},
    "descriptions": {},
    "claims": {"P31": [{"mainsnak": {"snaktype": "value", "property": "P31"}}]},
}


@pytest.fixture
def mock_service():
    with MockWikidataService() as service:
        service.add_entity(ENTITY)
        yield service


def call(service, **params):
    return requests.get(service.wikidata_api_url, params=params, timeout=5)


def test_search_finds_entity_by_label_prefix(mock_service):
    body = call(mock_service, action="wbsearchentities", search="test mus").json()

    assert [item["id"] for item in body["search"]] == ["Q999001"]


def test_entity_fetch_includes_claims_and_revision(mock_service):
    body = call(mock_service, action="wbgetentities", ids="Q999001").json()
    entity = body["entities"]["Q999001"]

    assert "P31" in entity["claims"]
    assert entity["lastrevid"] == 100


@pytest.mark.parametrize("error,status", [
    ("conflict", 200),
    ("api_error", 200),
    ("http_500", 500),
    ("http_503", 503),
])
def test_simulated_error_happens_once(mock_service, error, status):
    mock_service.fail_next("wbgetentities", error)

    first = call(mock_service, action="wbgetentities", ids="Q999001")
    second = call(mock_service, action="wbgetentities", ids="Q999001")

    assert first.status_code == status
    assert "error" in first.json()
    assert "entities" in second.json()
