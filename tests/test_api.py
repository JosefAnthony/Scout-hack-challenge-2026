import pytest

from routes import tasks as tasks_routes
from services.cache_service import save_tasks
from services.visit_service import get_visit_map
from utils.fetcher import FetchError


def make_task(qid="Q1", label="Test Person", difficulty="beginner", **overrides):
    task = {
        "qid": qid,
        "label": label,
        "country": "Nigeria",
        "topic": "musicians",
        "taskType": "missing_birthdate",
        "message": "Missing date of birth",
        "action": "Find and add a valid birth date",
        "property": "Date of Birth (P569)",
        "wikidataUrl": f"http://www.wikidata.org/entity/{qid}",
        "difficulty": difficulty,
        "hint": "try obituaries",
        "fetchedAt": None,
    }
    task.update(overrides)
    return task


@pytest.fixture
def client(temp_db):
    import app as flask_app
    flask_app.app.config["TESTING"] = True
    with flask_app.app.test_client() as c:
        yield c


# ================= COUNTRIES ENDPOINT =================

def test_countries_returns_seed_with_africa_first(client, monkeypatch):

    def unavailable():
        raise FetchError("WDQS down")

    monkeypatch.setattr(tasks_routes, "refresh_countries", unavailable)

    res = client.get("/api/tasks/countries")
    body = res.get_json()

    assert res.status_code == 200
    assert isinstance(body, list)
    assert body[0]["qid"] == "Q15"
    assert any(c["qid"] == "Q1033" and c["iso2"] == "NG" for c in body)


def test_all_filter_defaults_build_live_tasks(client, monkeypatch):
    bindings = [{
        "item": {"value": "http://www.wikidata.org/entity/Q77"},
        "itemLabel": {"value": "Global Writer"},
        "topicName": {"value": "writers"},
        "taskType": {"value": "missing_birthdate"},
    }]
    monkeypatch.setattr(tasks_routes, "run_query", lambda query: bindings)

    response = client.get("/api/tasks/?meta=1")
    body = response.get_json()

    assert response.status_code == 200
    assert body["total"] == 1
    assert body["tasks"][0]["country"] == "All countries"
    assert body["tasks"][0]["topic"] == "writers"
    assert body["tasks"][0]["taskType"] == "missing_birthdate"


# ================= TASKS ENDPOINT — FORMAT =================

def test_tasks_returns_array_for_backward_compatibility(client, temp_db):

    save_tasks([make_task()])

    res = client.get("/api/tasks/?country=nigeria&topic=musicians&type=missing_birthdate")
    body = res.get_json()

    assert res.status_code == 200
    assert isinstance(body, list)
    assert len(body) == 1
    assert body[0]["qid"] == "Q1"
    assert body[0]["hint"] is not None
    assert "fetchedAt" in body[0]


def test_tasks_meta_response(client, temp_db):

    save_tasks([make_task(qid=f"Q{i}") for i in range(25)])

    res = client.get("/api/tasks/?country=nigeria&topic=musicians&type=missing_birthdate&meta=1")
    body = res.get_json()

    assert res.status_code == 200
    assert isinstance(body, dict)
    assert body["total"] == 25
    assert body["limit"] == 20
    assert body["offset"] == 0
    assert len(body["tasks"]) == 20


def test_tasks_pagination(client, temp_db):

    save_tasks([make_task(qid=f"Q{i}") for i in range(25)])

    res = client.get("/api/tasks/?country=nigeria&topic=musicians&type=missing_birthdate&meta=1&limit=10&offset=20")
    body = res.get_json()

    assert len(body["tasks"]) == 5
    assert body["offset"] == 20


def test_tasks_difficulty_filter(client, temp_db):

    save_tasks([
        make_task(qid="Q1", difficulty="beginner"),
        make_task(qid="Q2", difficulty="intermediate"),
    ])

    res = client.get("/api/tasks/?country=nigeria&topic=musicians&type=missing_birthdate&difficulty=beginner")
    body = res.get_json()

    assert len(body) == 1
    assert body[0]["difficulty"] == "beginner"


# ================= TASKS ENDPOINT — ERRORS =================

def test_tasks_unknown_country_is_400(client):

    res = client.get("/api/tasks/?country=atlantis")

    assert res.status_code == 400
    assert "Unknown country" in res.get_json()["error"]


def test_tasks_unknown_country_no_trailing_slash(client):

    res = client.get("/api/tasks?country=atlantis")

    assert res.status_code == 400


def test_tasks_invalid_difficulty_is_400(client):

    res = client.get("/api/tasks/?difficulty=impossible")

    assert res.status_code == 400


def test_tasks_invalid_limit_is_400(client):

    res = client.get("/api/tasks/?limit=9999")

    assert res.status_code == 400


def test_tasks_unknown_topic_is_400(client):

    res = client.get("/api/tasks/?topic=chefs")

    assert res.status_code == 400


# ================= LIVE QUERIES (mocked WDQS) =================

def test_live_query_fetches_and_caches(client, temp_db, monkeypatch):

    bindings = [{"item": {"value": "http://www.wikidata.org/entity/Q77"},
                 "itemLabel": {"value": "Mock Person"}}]
    monkeypatch.setattr(tasks_routes, "run_query", lambda q: bindings)

    res = client.get("/api/tasks/?country=tanzania&topic=writers&type=missing_description&live=1")
    body = res.get_json()

    assert res.status_code == 200
    assert len(body) == 1
    assert body[0]["label"] == "Mock Person"
    assert body[0]["country"] == "Tanzania"

    cached = client.get("/api/tasks/?country=tanzania&topic=writers&type=missing_description").get_json()
    assert len(cached) == 1


def make_broad_bindings(count):
    return [
        {
            "item": {"value": f"http://www.wikidata.org/entity/Q{i}"},
            "itemLabel": {"value": f"Mock Person {i}"},
            "topicName": {"value": "musicians"},
            "taskType": {"value": "missing_birthdate"},
        }
        for i in range(1, count + 1)
    ]


def test_broad_live_query_caches_the_full_batch_and_pages_it(client, monkeypatch):

    captured = {}
    calls = {"count": 0}

    def fake_build(country, topic, task_type, limit=100):
        captured["limit"] = limit
        return "SELECT"

    def counted_query(q):
        calls["count"] += 1
        return make_broad_bindings(3)

    monkeypatch.setattr(tasks_routes, "build_query", fake_build)
    monkeypatch.setattr(tasks_routes, "run_query", counted_query)

    first = client.get("/api/tasks/?country=all&topic=all&type=any&meta=1&limit=2")
    second = client.get(
        "/api/tasks/?country=all&topic=all&type=any&meta=1&limit=2&offset=2"
    )
    body = first.get_json()

    assert captured["limit"] == 100
    assert body["limit"] == 2
    assert len(body["tasks"]) == 2
    assert body["total"] == 3
    assert body["sampled"] is True
    assert first.headers["X-Scout-Cache"] == "miss"
    assert calls["count"] == 1
    assert second.headers["X-Scout-Cache"] == "hit"
    assert len(second.get_json()["tasks"]) == 1
    assert calls["count"] == 1


def test_live_request_bypasses_and_refreshes_the_search_cache(client, monkeypatch):

    calls = {"count": 0}

    def counted_query(q):
        calls["count"] += 1
        return make_broad_bindings(2)

    monkeypatch.setattr(tasks_routes, "run_query", counted_query)

    assert client.get("/api/tasks/?country=all&topic=all&type=any&meta=1").headers[
        "X-Scout-Cache"
    ] == "miss"
    refreshed = client.get(
        "/api/tasks/?country=all&topic=all&type=any&meta=1&live=1"
    )

    assert refreshed.headers["X-Scout-Cache"] == "miss"
    assert calls["count"] == 2


def test_broad_live_query_is_not_capped_when_all_matches_return(client, monkeypatch):

    monkeypatch.setattr(tasks_routes, "run_query", lambda q: make_broad_bindings(1))

    res = client.get("/api/tasks/?country=all&topic=all&type=any&meta=1&limit=100")
    body = res.get_json()

    assert body["capped"] is False
    assert len(body["tasks"]) == 1


def test_tasks_accepts_a_limit_of_100(client, temp_db):

    save_tasks([make_task(qid=f"Q{i}") for i in range(3)])

    res = client.get(
        "/api/tasks/?country=nigeria&topic=musicians&type=missing_birthdate&limit=100"
    )

    assert res.status_code == 200


def test_live_failure_is_502(client, monkeypatch):

    def failing(q):
        raise FetchError("WDQS down")

    monkeypatch.setattr(tasks_routes, "run_query", failing)

    res = client.get("/api/tasks/?country=nigeria&live=1")

    assert res.status_code == 502
    assert "unavailable" in res.get_json()["error"]


def test_default_mode_never_hits_wdqs(client, monkeypatch):

    def failing(q):
        raise AssertionError("live WDQS query must not happen in cache-only mode")

    monkeypatch.setattr(tasks_routes, "run_query", failing)

    res = client.get("/api/tasks/?country=nigeria&topic=musicians&type=missing_birthdate")

    assert res.status_code == 200
    assert res.get_json() == []


# ================= CAMPAIGNS =================

def test_campaigns_list(client):

    res = client.get("/api/tasks/campaigns")
    body = res.get_json()

    assert res.status_code == 200
    ids = {c["id"] for c in body}
    assert "nigerian_musicians" in ids
    assert "women_in_science" in ids
    assert all(c["description"] and c["geographic_scope"] for c in body)


def test_campaigns_page_serves_full_campaign_listing(client):
    res = client.get("/campaigns")

    assert res.status_code == 200
    assert b"All campaigns" in res.data
    assert b"Explore tasks" in res.data
    assert b'<button class="campaign-action"' in res.data
    assert b'aria-expanded="false"' in res.data
    assert b"/api/tasks/campaign/" in res.data
    assert b"const CAMPAIGN_PAGE_SIZE = 10" in res.data
    assert b'class="campaign-pagination"' in res.data
    assert b"class=\"task-title\"" in res.data
    assert b"class=\"task-open\"" in res.data


def test_home_page_links_to_campaigns_and_features_subset(client):
    res = client.get("/")

    assert res.status_code == 200
    assert b'href="/campaigns"' in res.data
    assert b"Featured campaigns" in res.data
    assert b"Browse all campaigns" in res.data
    assert b'button.className = "featured-campaign"' in res.data
    assert b"runCampaign(c.id, button)" in res.data
    assert b'get("campaign")' in res.data
    assert b"fetchFormTasks(false, { auto: true })" not in res.data
    assert b"const PAGE_SIZE = 10" in res.data
    assert b'aria-label="Task result pages"' in res.data
    assert b'<option value="all" selected>All countries</option>' in res.data
    assert b'<option value="all" selected>All topics</option>' in res.data
    assert b'<option value="any" selected>Any missing property</option>' in res.data


def test_campaign_unknown_is_404(client):

    res = client.get("/api/tasks/campaign/nonexistent")

    assert res.status_code == 404


def test_campaign_run_merges_task_types_and_dedupes(client, monkeypatch):

    def fake_run_query(query):
        if "P136" in query:
            return [{"item": {"value": "http://www.wikidata.org/entity/Q1"},
                     "itemLabel": {"value": "Same Person"}}]
        return [
            {"item": {"value": "http://www.wikidata.org/entity/Q1"},
             "itemLabel": {"value": "Same Person"}},
            {"item": {"value": "http://www.wikidata.org/entity/Q2"},
             "itemLabel": {"value": "Other Person"}},
        ]

    monkeypatch.setattr(tasks_routes, "run_query", fake_run_query)

    res = client.get("/api/tasks/campaign/nigerian_musicians")
    body = res.get_json()

    assert res.status_code == 200
    qids = [t["qid"] for t in body]
    q1_tasks = [t for t in body if t["qid"] == "Q1"]

    # Same item may appear once per gap type (item + property + task type dedup)
    assert len(q1_tasks) == 2
    assert {t["taskType"] for t in q1_tasks} == {"missing_genre", "missing_birthdate"}
    assert set(qids) == {"Q1", "Q2"}


def test_campaign_wdqs_failure_is_502(client, monkeypatch):

    def failing(q):
        raise FetchError("WDQS down")

    monkeypatch.setattr(tasks_routes, "run_query", failing)

    res = client.get("/api/tasks/campaign/nigerian_musicians")

    assert res.status_code == 502


# ================= HOME PAGE =================

def test_home_page_serves(client):
    res = client.get("/")
    assert res.status_code == 200


# ================= SCOUT VISITS =================

def sign_in(client, username="Example"):
    with client.session_transaction() as session:
        session["user"] = {
            "username": username,
            "sub": 42,
            "editcount": 5088,
            "editcount_site": "wikidata",
        }


def test_track_visit_ignores_signed_out_requests(client):
    res = client.post("/api/tasks/visits", json={"qid": "Q42"})

    assert res.status_code == 204
    assert get_visit_map("Example") == {}


def test_track_visit_records_only_the_first_visit(client):
    sign_in(client)

    assert client.post("/api/tasks/visits", json={"qid": "Q42"}).status_code == 204
    first_seen = get_visit_map("Example")["Q42"]

    assert client.post("/api/tasks/visits", json={"qid": "Q42"}).status_code == 204
    assert get_visit_map("Example") == {"Q42": first_seen}


def test_track_visit_rejects_invalid_qids(client):
    sign_in(client)

    for qid in ["P31", "Q", "Qabc", "", "https://www.wikidata.org/entity/Q42"]:
        assert client.post("/api/tasks/visits", json={"qid": qid}).status_code == 400

    assert get_visit_map("Example") == {}


def test_signed_in_home_page_enables_visit_tracking(client):
    sign_in(client)

    html = client.get("/").get_data(as_text=True)

    assert 'data-track-visits="true"' in html
    assert "/static/visit-tracking.js?v=1" in html
    assert 'data-scout-qid="${esc(task.qid)}"' in html


def test_signed_out_home_page_does_not_enable_visit_tracking(client):
    html = client.get("/").get_data(as_text=True)

    assert "data-track-visits" not in html
