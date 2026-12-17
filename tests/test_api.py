import json

import pytest

from routes import tasks as tasks_routes
import utils.fetcher as fetcher
from services.cache_service import (
    count_refresh_requests,
    get_task_ids,
    link_combo_tasks,
    make_search_key,
    save_tasks,
)
from services.visit_service import get_visit_map
from utils.fetcher import FetchError


def make_task(qid="Q1", label="Test Person", difficulty="beginner",
              task_type="missing_birthdate", **overrides):
    task = {
        "qid": qid,
        "label": label,
        "country": "Nigeria",
        "topic": "musicians",
        "taskType": task_type,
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


def seed_pool(tasks, country="Nigeria", topic="musicians", task_type="missing_birthdate"):
    save_tasks(tasks)
    key = make_search_key(country, topic, task_type)
    link_combo_tasks(key, get_task_ids(tasks))
    return key


@pytest.fixture
def client(temp_db, monkeypatch):
    import app as flask_app
    flask_app.app.config["TESTING"] = True
    # Validation must not reach the live Wikidata API in unit tests.
    monkeypatch.setattr(
        tasks_routes,
        "filter_open_tasks",
        lambda tasks, memoized=False, language=None: (list(tasks), []),
    )
    monkeypatch.setattr(
        tasks_routes, "localize_labels", lambda tasks, language=None: tasks
    )
    with flask_app.app.test_client() as c:
        yield c


# ================= COUNTRIES ENDPOINT =================

def test_countries_returns_seed_with_africa_first(client, monkeypatch):
    from services import country_service

    def unavailable(query):
        raise AssertionError("country requests must never query WDQS")

    monkeypatch.setattr(country_service, "run_query", unavailable)

    res = client.get("/api/tasks/countries")
    body = res.get_json()

    assert res.status_code == 200
    assert isinstance(body, list)
    assert body[0]["qid"] == "Q15"
    assert any(c["qid"] == "Q1033" and c["iso2"] == "NG" for c in body)


def test_all_filter_defaults_serve_the_pool(client, monkeypatch):
    tasks = [{
        "qid": "Q77",
        "label": "Global Writer",
        "country": "All countries",
        "topic": "writers",
        "taskType": "missing_birthdate",
        "message": "Missing date of birth",
        "action": "Add a date",
        "property": "Date of Birth (P569)",
        "difficulty": "beginner",
        "wikidataUrl": "http://www.wikidata.org/entity/Q77",
    }]
    seed_pool(tasks, country="All countries", topic="all", task_type="any")

    response = client.get("/api/tasks/?meta=1")
    body = response.get_json()

    assert response.status_code == 200
    assert body["total"] == 1
    assert body["tasks"][0]["country"] == "All countries"
    assert body["tasks"][0]["topic"] == "writers"
    assert body["tasks"][0]["taskType"] == "missing_birthdate"


# ================= TASKS ENDPOINT — FORMAT =================

def test_tasks_response_is_paged(client, temp_db):

    seed_pool([make_task()])

    res = client.get("/api/tasks/?country=nigeria&topic=musicians&type=missing_birthdate")
    body = res.get_json()

    assert res.status_code == 200
    assert isinstance(body, dict)
    assert len(body["tasks"]) == 1
    assert body["tasks"][0]["qid"] == "Q1"
    assert body["tasks"][0]["hint"] is not None
    assert "fetchedAt" in body["tasks"][0]


def test_tasks_meta_response(client, temp_db):

    seed_pool([make_task(qid=f"Q{i}") for i in range(25)])

    res = client.get("/api/tasks/?country=nigeria&topic=musicians&type=missing_birthdate&meta=1")
    body = res.get_json()

    assert res.status_code == 200
    assert isinstance(body, dict)
    assert body["total"] == 25
    assert body["limit"] == 20
    assert body["cursor"] is None
    assert len(body["tasks"]) == 20
    assert body["nextCursor"] is not None


def test_tasks_keyset_pagination(client, temp_db):

    seed_pool([make_task(qid=f"Q{i}") for i in range(25)])

    first = client.get(
        "/api/tasks/?country=nigeria&topic=musicians&type=missing_birthdate"
        "&meta=1&limit=10"
    ).get_json()
    second = client.get(
        "/api/tasks/?country=nigeria&topic=musicians&type=missing_birthdate"
        f"&meta=1&limit=10&cursor={first['nextCursor']}"
    ).get_json()

    assert len(first["tasks"]) == 10
    assert len(second["tasks"]) == 10
    assert second["cursor"] == first["nextCursor"]
    assert not ({t["qid"] for t in first["tasks"]} &
                {t["qid"] for t in second["tasks"]})


def test_tasks_difficulty_filter(client, temp_db):

    seed_pool([
        make_task(qid="Q1", difficulty="beginner"),
        make_task(qid="Q2", difficulty="intermediate"),
    ])

    res = client.get(
        "/api/tasks/?country=nigeria&topic=musicians&type=missing_birthdate"
        "&difficulty=beginner"
    )
    body = res.get_json()

    assert len(body["tasks"]) == 1
    assert body["tasks"][0]["difficulty"] == "beginner"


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


def test_tasks_rejects_a_property_outside_its_topic(client):

    res = client.get(
        "/api/tasks/?country=nigeria&topic=writers&type=missing_genre"
    )

    assert res.status_code == 400
    assert "does not apply" in res.get_json()["error"]


# ================= LIVE QUERIES (mocked WDQS) =================

def test_live_request_queues_a_background_refresh(client, temp_db):

    res = client.get(
        "/api/tasks/?country=tanzania&topic=writers&type=missing_description&live=1"
    )
    body = res.get_json()

    assert res.status_code == 200
    assert res.headers["X-Scout-Cache"] == "queued"
    assert body["discovering"] is True
    assert count_refresh_requests() >= 1


def test_first_narrow_visit_queues_refresh_without_wdqs(client, monkeypatch):

    def failing(q):
        raise AssertionError("page loads must never run SPARQL")

    monkeypatch.setattr(fetcher, "run_query", failing)

    res = client.get(
        "/api/tasks/?country=tanzania&topic=writers&type=missing_description"
    )
    body = res.get_json()

    assert res.status_code == 200
    assert body["tasks"] == []
    assert body["discovering"] is True
    assert count_refresh_requests() >= 1


def test_broad_combo_with_empty_pool_queues_refresh(client, monkeypatch):

    def failing(q):
        raise AssertionError("broad combos must not run SPARQL on a page load")

    monkeypatch.setattr(fetcher, "run_query", failing)

    res = client.get("/api/tasks/?country=all&topic=all&type=any&meta=1")
    body = res.get_json()

    assert res.status_code == 200
    assert body["tasks"] == []
    assert body["discovering"] is True
    assert count_refresh_requests() >= 1


def test_broad_combo_pages_from_the_pool_without_wdqs(client, monkeypatch):

    seed_pool(
        [make_task(qid=f"Q{i}") for i in range(1, 4)],
        country="All countries", topic="all", task_type="any",
    )

    def failing(q):
        raise AssertionError("broad page loads must never query WDQS")

    monkeypatch.setattr(fetcher, "run_query", failing)

    first = client.get("/api/tasks/?country=all&topic=all&type=any&meta=1&limit=2")
    second = client.get(
        "/api/tasks/?country=all&topic=all&type=any&meta=1&limit=2"
        f"&cursor={first.get_json()['nextCursor']}"
    )
    body = first.get_json()

    assert first.status_code == 200
    assert body["limit"] == 2
    assert len(body["tasks"]) == 2
    assert body["total"] == 3
    assert body["sampled"] is True
    assert len(second.get_json()["tasks"]) == 1
    assert not ({t["qid"] for t in body["tasks"]} &
                {t["qid"] for t in second.get_json()["tasks"]})


def test_live_request_does_not_run_wdqs_on_the_page_load(client, monkeypatch):

    seed_pool([make_task(qid="Q9")])

    def failing(q):
        raise AssertionError("live=1 must queue a refresh, not query WDQS inline")

    monkeypatch.setattr(fetcher, "run_query", failing)

    res = client.get(
        "/api/tasks/?country=nigeria&topic=musicians&type=missing_birthdate&live=1"
    )
    body = res.get_json()

    assert res.status_code == 200
    assert res.headers["X-Scout-Cache"] == "queued"
    assert body["discovering"] is True
    assert [task["qid"] for task in body["tasks"]] == ["Q9"]


def test_tasks_rejects_a_limit_over_20(client, temp_db):

    seed_pool([make_task(qid=f"Q{i}") for i in range(3)])

    res = client.get(
        "/api/tasks/?country=nigeria&topic=musicians&type=missing_birthdate&limit=100"
    )

    assert res.status_code == 400
    assert "limit must be between 1 and 20" in res.get_json()["error"]


def test_live_failure_does_not_break_the_page(client, monkeypatch):

    seed_pool([make_task(qid="Q8")])

    def failing(q):
        raise FetchError("WDQS down")

    monkeypatch.setattr(fetcher, "run_query", failing)

    res = client.get(
        "/api/tasks/?country=nigeria&topic=musicians&type=missing_birthdate&live=1"
    )
    body = res.get_json()

    assert res.status_code == 200
    assert body["discovering"] is True
    assert [task["qid"] for task in body["tasks"]] == ["Q8"]


def test_default_mode_never_hits_wdqs_when_pool_is_warm(client, monkeypatch):

    seed_pool([make_task(qid="Q7")])

    def failing(q):
        raise AssertionError("live WDQS query must not happen in cache-only mode")

    monkeypatch.setattr(fetcher, "run_query", failing)

    res = client.get("/api/tasks/?country=nigeria&topic=musicians&type=missing_birthdate")

    assert res.status_code == 200
    assert [task["qid"] for task in res.get_json()["tasks"]] == ["Q7"]


# ================= CAMPAIGNS =================

def test_campaigns_list(client):

    res = client.get("/api/tasks/campaigns")
    body = res.get_json()

    assert res.status_code == 200
    ids = {c["id"] for c in body}
    assert "nigerian_musicians" in ids
    assert "women_in_science" in ids
    assert all(c["description"] and c["geographic_scope"] for c in body)


def test_campaigns_list_can_filter_by_status(client):
    response = client.get("/api/tasks/campaigns?status=draft")

    assert response.status_code == 200
    assert [campaign["id"] for campaign in response.get_json()] == [
        "politicians_cleanup"
    ]
    assert response.get_json()[0]["status"] == "draft"


def test_campaigns_list_can_search_name_and_description(client):
    response = client.get("/api/tasks/campaigns?search=AFRICAN")

    assert response.status_code == 200
    assert {campaign["id"] for campaign in response.get_json()} == {
        "african_writers",
        "politicians_cleanup",
        "women_in_science",
    }

    response = client.get(
        "/api/tasks/campaigns?search=people&status=published"
    )
    assert response.status_code == 200
    assert response.get_json() == []


def test_campaign_tasks_can_queue_an_idempotent_refresh(client):
    first = client.post("/api/tasks/campaign/nigerian_musicians/refresh")
    second = client.post("/api/tasks/campaign/nigerian_musicians/refresh")

    assert first.status_code == 200
    assert second.status_code == 200
    assert first.get_json()["status"] == "queued"
    assert all(
        item["status"] == "queued"
        for item in first.get_json()["refreshes"]
    )
    assert count_refresh_requests() == 2


def test_campaign_refresh_rejects_unknown_campaign(client):
    response = client.post("/api/tasks/campaign/unknown/refresh")

    assert response.status_code == 404


def test_campaigns_page_serves_full_campaign_listing(client):
    res = client.get("/campaigns")

    assert res.status_code == 200
    assert b"All campaigns" in res.data
    assert b"Campaign details" in res.data
    assert b"/campaigns/${encodeURIComponent(campaign.id)}" in res.data
    assert b"Explore tasks" in res.data
    assert b'<button class="campaign-action"' in res.data
    assert b'aria-expanded="false"' in res.data
    assert b"/api/tasks/campaign/" in res.data
    assert b"const CAMPAIGN_PAGE_SIZE = 10" in res.data
    assert b"const TASK_LABELS =" in res.data
    assert b'class="campaign-pagination"' in res.data
    assert b"class=\"task-title\"" in res.data
    assert b"class=\"task-open\"" in res.data
    assert b'id="statusFilter"' in res.data
    assert b"All statuses" in res.data
    assert b'id="campaignSearch"' in res.data
    assert b"Refresh from Wikidata" in res.data


def test_published_campaigns_have_stable_detail_pages(client):
    campaigns = client.get("/api/tasks/campaigns").get_json()

    for campaign in campaigns:
        response = client.get(f"/campaigns/{campaign['id']}")

        assert response.status_code == 200
        assert campaign["name"].encode() in response.data
        assert campaign["status"].title().encode() in response.data
        assert b"Campaign tasks" in response.data
        assert b"taskTypeFilter" in response.data
        assert b"difficultyFilter" in response.data
        assert b"taskSearch" in response.data
        assert b"Refresh tasks" in response.data
        assert b"Open in task finder" in response.data


def test_unknown_campaign_detail_is_404(client):
    assert client.get("/campaigns/not-a-published-campaign").status_code == 404


def test_home_page_links_to_campaigns_and_features_subset(client):
    res = client.get("/")

    assert res.status_code == 200
    assert b'href="/campaigns"' in res.data
    assert b"Featured campaigns" in res.data
    assert b"Browse all campaigns" in res.data
    assert b'button.className = "featured-campaign"' in res.data
    assert b"runCampaign(c.id, button)" in res.data
    assert b'get("campaign")' in res.data
    assert b"fetchFormTasks(false, { auto: true })" in res.data
    assert b"const PAGE_SIZE = 20" in res.data
    assert b"function scheduleDiscoveryPoll()" in res.data
    assert b"checking again shortly" in res.data
    assert b'aria-label="Task result pages"' in res.data
    assert b'<option value="all" selected>All countries</option>' in res.data
    assert b'<option value="footballers">Footballers</option>' in res.data
    assert res.data.count(b'<option value="all" selected>All topics</option>') == 1
    assert res.data.count(
        b'<option value="any" selected>Any missing property</option>'
    ) == 1
    assert b"const PROPERTY_TOPICS =" in res.data
    assert b"function propertyAvailableForTopic" in res.data


def test_campaign_unknown_is_404(client):

    res = client.get("/api/tasks/campaign/nonexistent")

    assert res.status_code == 404


def test_campaign_run_merges_task_types_and_dedupes(client, monkeypatch):

    def failing(q):
        raise AssertionError("campaign page loads must never run SPARQL")

    monkeypatch.setattr(fetcher, "run_query", failing)

    seed_pool(
        [make_task(qid="Q1", task_type="missing_genre"),
         make_task(qid="Q2", topic="musicians", task_type="missing_genre")],
        topic="musicians", task_type="missing_genre",
    )
    seed_pool(
        [make_task(qid="Q1", task_type="missing_birthdate"),
         make_task(qid="Q2", topic="musicians", task_type="missing_birthdate")],
        topic="musicians", task_type="missing_birthdate",
    )

    res = client.get("/api/tasks/campaign/nigerian_musicians")
    body = res.get_json()

    assert res.status_code == 200
    qids = [t["qid"] for t in body["tasks"]]
    q1_tasks = [t for t in body["tasks"] if t["qid"] == "Q1"]

    # Same item may appear once per gap type (item + property + task type dedup)
    assert len(q1_tasks) == 2
    assert {t["taskType"] for t in q1_tasks} == {"missing_genre", "missing_birthdate"}
    assert set(qids) == {"Q1", "Q2"}


def test_campaign_never_calls_wdqs(client, monkeypatch):

    def failing(q):
        raise AssertionError("campaign requests must never query WDQS")

    monkeypatch.setattr(fetcher, "run_query", failing)

    res = client.get("/api/tasks/campaign/nigerian_musicians")

    assert res.status_code == 200
    assert res.get_json()["tasks"] == []
    assert res.get_json()["discovering"] is True


def test_campaign_tasks_support_cursor_pagination(client):
    seed_pool(
        [make_task(qid="Q10", task_type="missing_birthdate"),
         make_task(qid="Q11", task_type="missing_birthdate")],
        topic="musicians", task_type="missing_birthdate",
    )

    first = client.get(
        "/api/tasks/campaign/nigerian_musicians?limit=1"
    )
    first_body = first.get_json()
    assert first.status_code == 200
    assert len(first_body["tasks"]) == 1
    assert first_body["hasMore"] is True

    second = client.get(
        "/api/tasks/campaign/nigerian_musicians"
        f"?limit=1&cursor={first_body['nextCursor']}"
    )
    assert second.status_code == 200
    assert len(second.get_json()["tasks"]) == 1
    assert second.get_json()["tasks"][0]["qid"] != first_body["tasks"][0]["qid"]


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



def claim_csrf_headers(client):
    response = client.get("/api/tasks/claims/csrf")
    assert response.status_code == 200
    return {"X-CSRF-Token": response.get_json()["csrf_token"]}


def test_prepare_claim_requires_sign_in(client):
    response = client.post("/api/tasks/claims/prepare", json={
        "qid": "Q42",
        "task_type": "missing_birthdate",
        "value": "1980-01-01",
    })
    assert response.status_code == 401


def test_prepare_claim_rejects_invalid_csrf(client):
    sign_in(client)
    response = client.post(
        "/api/tasks/claims/prepare",
        headers={"X-CSRF-Token": "invalid"},
        json={
            "qid": "Q42",
            "task_type": "missing_birthdate",
            "value": "1980-01-01",
        },
    )
    assert response.status_code == 400


def test_prepare_claim_with_reference(client, monkeypatch):
    sign_in(client)
    monkeypatch.setattr(
        tasks_routes,
        "get_entities",
        lambda qids: {qid: {"claims": {}} for qid in qids},
    )

    response = client.post(
        "/api/tasks/claims/prepare",
        headers=claim_csrf_headers(client),
        json={
            "qid": "Q42",
            "task_type": "missing_birthdate",
            "value": "1980-01-01",
            "source_url": "https://example.org/source",
        },
    )

    assert response.status_code == 200
    result = response.get_json()
    assert result["status"] == "prepared"
    assert result["submission_enabled"] is False

    payload = result["payload"]
    data = json.loads(payload["data"])
    statement = data["claims"]["P569"][0]
    assert statement["references"][0]["snaks"]["P854"][0]["datavalue"]["value"] == (
        "https://example.org/source"
    )


def test_prepare_claim_without_reference(client, monkeypatch):
    sign_in(client)
    monkeypatch.setattr(
        tasks_routes,
        "get_entities",
        lambda qids: {qid: {"claims": {}} for qid in qids},
    )

    response = client.post(
        "/api/tasks/claims/prepare",
        headers=claim_csrf_headers(client),
        json={
            "qid": "Q42",
            "task_type": "missing_birthdate",
            "value": "1980-01-01",
        },
    )

    assert response.status_code == 200
    data = json.loads(response.get_json()["payload"]["data"])
    statement = data["claims"]["P569"][0]
    assert "references" not in statement


def test_prepare_claim_rejects_invalid_reference_url(client, monkeypatch):
    sign_in(client)
    monkeypatch.setattr(
        tasks_routes,
        "get_entities",
        lambda qids: {qid: {"claims": {}} for qid in qids},
    )

    response = client.post(
        "/api/tasks/claims/prepare",
        headers=claim_csrf_headers(client),
        json={
            "qid": "Q42",
            "task_type": "missing_birthdate",
            "value": "1980-01-01",
            "source_url": "ftp://example.org/source",
        },
    )

    assert response.status_code == 400
    assert "Reference URL" in response.get_json()["error"]


def test_prepare_claim_rejects_unsupported_task_type(client):
    sign_in(client)
    response = client.post(
        "/api/tasks/claims/prepare",
        headers=claim_csrf_headers(client),
        json={
            "qid": "Q42",
            "task_type": "missing_reference",
            "value": "Q30",
        },
    )
    assert response.status_code == 400


@pytest.mark.parametrize("task_type", [[], {}, 123, None])
def test_prepare_claim_rejects_non_string_task_type(client, task_type):
    sign_in(client)

    response = client.post(
        "/api/tasks/claims/prepare",
        headers=claim_csrf_headers(client),
        json={
            "qid": "Q42",
            "task_type": task_type,
            "value": "1980-01-01",
        },
    )

    assert response.status_code == 400
    assert response.get_json()["error"] == "Unsupported claim task type"


def test_prepare_claim_rejects_nonexistent_entity(client, monkeypatch):
    sign_in(client)
    monkeypatch.setattr(
        tasks_routes,
        "get_entities",
        lambda qids: {},
    )

    response = client.post(
        "/api/tasks/claims/prepare",
        headers=claim_csrf_headers(client),
        json={
            "qid": "Q42",
            "task_type": "missing_birthdate",
            "value": "1980-01-01",
        },
    )

    assert response.status_code == 404
    assert response.get_json()["error"] == "Wikidata item was not found"


def test_prepare_claim_rejects_resolved_task(client, monkeypatch):
    sign_in(client)
    monkeypatch.setattr(
        tasks_routes,
        "get_entities",
        lambda qids: {
            qid: {
                "claims": {
                    "P569": [{"id": "Q42$existing-statement"}]
                }
            }
            for qid in qids
        },
    )

    response = client.post(
        "/api/tasks/claims/prepare",
        headers=claim_csrf_headers(client),
        json={
            "qid": "Q42",
            "task_type": "missing_birthdate",
            "value": "1980-01-01",
        },
    )

    assert response.status_code == 409
    assert response.get_json()["error"] == "This task is already resolved"


def test_prepare_claim_handles_wikidata_api_error(client, monkeypatch):
    sign_in(client)

    def raise_api_error(qids):
        raise tasks_routes.WikidataApiError("Wikidata unavailable")

    monkeypatch.setattr(
        tasks_routes,
        "get_entities",
        raise_api_error,
    )

    response = client.post(
        "/api/tasks/claims/prepare",
        headers=claim_csrf_headers(client),
        json={
            "qid": "Q42",
            "task_type": "missing_birthdate",
            "value": "1980-01-01",
        },
    )

    assert response.status_code == 503
    assert "Could not verify" in response.get_json()["error"]
