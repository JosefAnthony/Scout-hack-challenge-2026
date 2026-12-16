import urllib.parse

import pytest
import requests

from services import validation_service
from services.country_service import resolve_country
from services.sparql_builder import build_query
from services.task_search import search_tasks
from tests.mock_wikidata import MockWikidataService
from utils import fetcher, wikidata_api


@pytest.fixture(autouse=True)
def clean_validation_memo():
    validation_service.clear_memo()
    yield
    validation_service.clear_memo()


@pytest.fixture(autouse=True)
def network_guard(monkeypatch):
    """Block and record any external HTTP request during these tests."""
    state = {"allowed": [], "blocked": []}
    real_request = requests.sessions.Session.request

    def guarded_request(self, method, url, *args, **kwargs):
        hostname = urllib.parse.urlparse(str(url)).hostname
        if hostname not in {"127.0.0.1", "localhost"}:
            state["blocked"].append(str(url))
            raise AssertionError(
                f"External network access blocked in mock mode: {url}"
            )
        state["allowed"].append(str(url))
        return real_request(self, method, url, *args, **kwargs)

    monkeypatch.setattr(
        requests.sessions.Session,
        "request",
        guarded_request,
    )
    return state


@pytest.fixture
def mock_wikidata(monkeypatch):
    service = MockWikidataService().start()
    for name, value in service.env_overrides().items():
        monkeypatch.setenv(name, value)
    try:
        yield service
    finally:
        service.stop()


@pytest.fixture
def client(temp_db, mock_wikidata):
    import app as flask_app

    flask_app.app.config["TESTING"] = True
    with flask_app.app.test_client() as test_client:
        yield test_client


def _qid(binding):
    return binding["item"]["value"].rsplit("/", 1)[-1]


def test_mock_service_serves_deterministic_wdqs_fixtures(
    mock_wikidata, network_guard
):
    query = build_query("nigeria", "musicians", "missing_birthdate")
    first = fetcher.run_query(query)
    second = fetcher.run_query(query)

    assert first == second
    assert [_qid(binding) for binding in first] == ["Q1001", "Q1002"]
    assert all(
        binding["taskType"]["value"] == "missing_birthdate"
        for binding in first
    )

    any_bindings = fetcher.run_query(
        build_query("nigeria", "musicians", "any")
    )
    assert [
        (_qid(binding), binding["taskType"]["value"])
        for binding in any_bindings
    ] == [
        ("Q1001", "missing_birthdate"),
        ("Q1003", "missing_description"),
    ]
    assert fetcher.run_query(
        "SELECT ?item WHERE { ?item wdt:P999 ?value. }"
    ) == []

    requests_seen = mock_wikidata.requests
    assert len(requests_seen) == 4
    assert all(entry["endpoint"] == "wdqs" for entry in requests_seen)
    assert network_guard["blocked"] == []
    assert all(
        urllib.parse.urlparse(url).hostname == "127.0.0.1"
        for url in network_guard["allowed"]
    )


def test_mock_service_serves_deterministic_wbgetentities_fixtures(
    mock_wikidata, network_guard
):
    first = wikidata_api.get_entities(
        ["Q1001", "Q1002", "Q9999", "Q1001"]
    )
    second = wikidata_api.get_entities(["Q1001", "Q1002", "Q9999"])

    assert first == second
    assert set(first) == {"Q1001", "Q1002"}
    assert first["Q1001"]["labels"]["en"]["value"] == "Ada Example"
    assert first["Q1001"]["descriptions"]["en"]["value"] == (
        "Nigerian musician"
    )
    assert "P569" not in first["Q1001"]["claims"]
    assert "P569" in first["Q1002"]["claims"]
    assert first["Q1001"]["claims"]["P27"][0]["references"] == []

    entity_requests = [
        entry for entry in mock_wikidata.requests
        if entry["endpoint"] == "wbgetentities"
    ]
    assert len(entity_requests) == 2
    assert entity_requests[0]["ids"] == ["Q1001", "Q1002", "Q9999"]
    assert network_guard["blocked"] == []


def test_task_search_integration_runs_offline(
    temp_db, mock_wikidata, network_guard
):
    resolved = resolve_country("nigeria")
    assert resolved is not None

    tasks = search_tasks(resolved, "musicians", "missing_birthdate", 20)

    assert [task["qid"] for task in tasks] == ["Q1001"]
    assert tasks[0]["label"] == "Ada Example"
    assert tasks[0]["taskType"] == "missing_birthdate"

    assert [entry["endpoint"] for entry in mock_wikidata.requests] == [
        "wdqs",
        "wbgetentities",
    ]
    assert mock_wikidata.requests[1]["ids"] == ["Q1001", "Q1002"]
    assert network_guard["blocked"] == []
    assert network_guard["allowed"]
    assert all(
        urllib.parse.urlparse(url).hostname == "127.0.0.1"
        for url in network_guard["allowed"]
    )


def test_flask_api_runs_offline_with_mock_service(
    client, mock_wikidata, network_guard
):
    response = client.get(
        "/api/tasks/?country=nigeria&topic=musicians"
        "&type=missing_birthdate"
    )

    assert response.status_code == 200
    body = response.get_json()
    assert [task["qid"] for task in body["tasks"]] == ["Q1001"]
    assert body["tasks"][0]["label"] == "Ada Example"
    assert body["tasks"][0]["taskType"] == "missing_birthdate"
    assert body["total"] == 1
    assert body["discovering"] is False

    any_response = client.get(
        "/api/tasks/?country=nigeria&topic=musicians&type=any"
    )
    assert any_response.status_code == 200
    any_tasks = any_response.get_json()["tasks"]
    assert [
        (task["qid"], task["taskType"], task["label"])
        for task in any_tasks
    ] == [
        ("Q1001", "missing_birthdate", "Ada Example"),
        ("Q1003", "missing_description", "Chidi Draft"),
    ]
    description_task = next(
        task for task in any_tasks if task["taskType"] == "missing_description"
    )
    assert description_task["language"] == "en"

    endpoints = [entry["endpoint"] for entry in mock_wikidata.requests]
    assert endpoints.count("wdqs") >= 2
    assert endpoints.count("wbgetentities") >= 2
    assert network_guard["blocked"] == []
    assert all(
        urllib.parse.urlparse(url).hostname == "127.0.0.1"
        for url in network_guard["allowed"]
    )


def test_mock_mode_guard_blocks_external_hosts(network_guard):
    with pytest.raises(AssertionError, match="External network access blocked"):
        requests.get("https://query.wikidata.org/sparql", timeout=1)

    assert network_guard["blocked"] == [
        "https://query.wikidata.org/sparql"
    ]


def test_entity_endpoint_serves_mock_entity_and_validates_qid(
        client, mock_wikidata, network_guard):
    response = client.get("/api/tasks/entities/Q1001")

    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "private, no-store"
    body = response.get_json()
    assert body["qid"] == "Q1001"
    assert body["entity"]["claims"]["P27"][0]["references"] == []

    missing = client.get("/api/tasks/entities/Q9999")
    assert missing.status_code == 404
    assert "unavailable" in missing.get_json()["error"]

    invalid = client.get("/api/tasks/entities/not-a-qid")
    assert invalid.status_code == 400
    assert "Invalid Wikidata item ID" in invalid.get_json()["error"]
    assert network_guard["blocked"] == []


def test_entity_endpoint_reports_fetch_failure(client, monkeypatch):
    from routes import tasks as tasks_routes
    from utils.wikidata_api import WikidataApiError

    def failing(qids):
        raise WikidataApiError("API down")

    monkeypatch.setattr(tasks_routes, "get_entities", failing)

    response = client.get("/api/tasks/entities/Q1001")

    assert response.status_code == 502
    assert "Could not load current Wikidata data" in response.get_json()["error"]


def test_endpoint_helpers_keep_public_defaults(monkeypatch):
    monkeypatch.delenv("SCOUT_WDQS_URL", raising=False)
    monkeypatch.delenv("SCOUT_WIKIDATA_API_URL", raising=False)

    assert fetcher.get_wdqs_url() == fetcher.WDQS_URL
    assert fetcher.get_wdqs_url() == "https://query.wikidata.org/sparql"
    assert wikidata_api.get_api_url() == wikidata_api.API_URL
    assert wikidata_api.get_api_url() == "https://www.wikidata.org/w/api.php"


def test_fetch_entity_returns_normalized_entity(mock_wikidata, network_guard):
    entity = wikidata_api.fetch_entity("Q1001")

    assert entity is not None
    assert entity.qid == "Q1001"
    assert "en" in entity.labels
    assert entity.labels["en"].value == "Ada Example"
    assert "en" in entity.descriptions
    assert entity.descriptions["en"].value == "Nigerian musician"
    assert "P27" in entity.claims
    assert len(entity.claims["P27"]) == 1
    claim = entity.claims["P27"][0]
    assert claim.property_id == "P27"
    assert claim.mainsnak.get("property") == "P27"
    assert claim.rank == "normal"
    assert entity.revision is not None
    assert entity.last_rev_id is None  # Not in mock fixture
    assert entity.modified is None  # Not in mock fixture


def test_fetch_entity_returns_none_for_missing_entity(mock_wikidata, network_guard):
    entity = wikidata_api.fetch_entity("Q9999")

    assert entity is None


def test_fetch_entity_returns_none_for_invalid_qid(mock_wikidata, network_guard):
    entity = wikidata_api.fetch_entity("not-a-qid")

    assert entity is None


def test_fetch_entity_handles_malformed_response(monkeypatch, mock_wikidata, network_guard):
    from utils.wikidata_api import WikidataApiError

    def failing(qids, props, languages):
        raise WikidataApiError("Malformed response")

    monkeypatch.setattr("utils.wikidata_api._fetch_batch", failing)

    with pytest.raises(WikidataApiError):
        wikidata_api.fetch_entity("Q1001")


def test_fetch_entity_handles_timeout(monkeypatch, mock_wikidata, network_guard):
    from utils.wikidata_api import WikidataApiError

    def timeout_fetch(qids, props, languages):
        raise wikidata_api.WikidataApiError("Wikidata API unavailable after 3 attempts")

    monkeypatch.setattr("utils.wikidata_api._fetch_batch", timeout_fetch)

    with pytest.raises(WikidataApiError):
        wikidata_api.fetch_entity("Q1001")


def test_fetch_entity_normalizes_claims_with_references(mock_wikidata, network_guard):
    entity = wikidata_api.fetch_entity("Q1002")

    assert entity is not None
    assert "P27" in entity.claims
    claim = entity.claims["P27"][0]
    assert claim.property_id == "P27"
    # Q1002 has references on P27
    assert isinstance(claim.references, list)
