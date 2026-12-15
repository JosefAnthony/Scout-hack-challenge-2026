import sqlite3
from datetime import datetime, timedelta, timezone

import pytest
import requests

from services.cache_service import save_tasks
from services.visit_service import record_visit


@pytest.fixture
def client(temp_db):
    import app as flask_app

    flask_app.app.config["TESTING"] = True
    with flask_app.app.test_client() as test_client:
        yield test_client


def sign_in(client, username="Example"):
    with client.session_transaction() as session:
        session["user"] = {
            "username": username,
            "editcount": 10,
            "editcount_site": "wikidata",
        }


def make_task(qid="Q1", task_type="missing_birthdate", country="Nigeria"):
    return {
        "qid": qid,
        "label": "Campaign activity test item",
        "country": country,
        "topic": "musicians",
        "taskType": task_type,
        "message": "Missing information",
        "action": "Add the missing information",
        "property": "Date of birth",
        "wikidataUrl": f"https://www.wikidata.org/entity/{qid}",
        "difficulty": "beginner",
    }


class FakeResponse:
    def __init__(self, items):
        self._items = items

    def raise_for_status(self):
        return None

    def json(self):
        return {"query": {"usercontribs": self._items}}


def contribution(title, timestamp, revid=1):
    return {
        "title": title,
        "timestamp": timestamp.isoformat(),
        "revid": revid,
    }


def musicians_campaign(body):
    return next(
        campaign for campaign in body
        if campaign["id"] == "nigerian_musicians"
    )


def test_anonymous_campaign_list_has_no_activity_and_no_wikidata_calls(
    client,
    monkeypatch,
):
    def fail_get(*args, **kwargs):
        raise AssertionError("Anonymous campaign listing must not query Wikidata")

    monkeypatch.setattr("services.contributions.requests.get", fail_get)

    response = client.get("/api/tasks/campaigns")

    assert response.status_code == 200
    assert all("activity" not in campaign for campaign in response.get_json())
    assert (
        b"Sign in to see your personal campaign task activity."
        in client.get("/campaigns").data
    )


def test_signed_in_campaigns_page_explains_personal_activity(client):
    sign_in(client)

    response = client.get("/campaigns")

    assert response.status_code == 200
    assert (
        b"Your campaign activity matches your Scout-opened tasks"
        in response.data
    )


def test_signed_in_campaign_list_aggregates_bounded_personal_activity(
    client,
    monkeypatch,
):
    sign_in(client)
    now = datetime.now(timezone.utc)
    save_tasks([
        make_task("Q42", "missing_birthdate"),
        make_task("Q43", "missing_genre"),
        make_task("Q44", "missing_birthdate"),
    ])
    record_visit(
        "Example",
        "Q42",
        first_seen=(now - timedelta(hours=2)).isoformat(),
    )
    record_visit(
        "Example",
        "Q43",
        first_seen=(now - timedelta(minutes=30)).isoformat(),
    )
    record_visit(
        "Example",
        "Q44",
        first_seen=(now - timedelta(days=100)).isoformat(),
    )

    requests_seen = []

    def fake_get(url, **kwargs):
        requests_seen.append((url, kwargs))
        return FakeResponse([
            contribution("Q42", now, revid=123),
            contribution("Q43", now - timedelta(hours=1), revid=124),
            contribution("Q999", now, revid=125),
            contribution("Q44", now, revid=126),
        ])

    monkeypatch.setattr("services.contributions.requests.get", fake_get)

    response = client.get("/api/tasks/campaigns")

    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "private, no-store"
    assert len(requests_seen) == 1
    assert requests_seen[0][1]["params"]["ucuser"] == "Example"
    assert requests_seen[0][1]["params"]["uclimit"] == "500"

    activity = musicians_campaign(response.get_json())["activity"]
    assert activity["available"] is True
    assert activity["window_days"] == 90
    assert activity["opened_tasks"] == 2
    assert activity["completed_tasks"] == 1
    assert activity["truncated"] is False
    assert activity["period_start"] <= activity["period_end"]


def test_all_country_campaign_matches_tasks_from_other_countries(
    client,
    monkeypatch,
):
    from services.campaigns import get_editor_campaign_activity

    now = datetime.now(timezone.utc)
    save_tasks([make_task("Q77", country="Ghana")])
    record_visit(
        "Example",
        "Q77",
        first_seen=(now - timedelta(hours=1)).isoformat(),
    )
    monkeypatch.setattr(
        "services.campaigns.fetch_contributions",
        lambda *args, **kwargs: [{"title": "Q77"}],
    )
    campaign = {
        "id": "all_musicians",
        "country": "ALL",
        "topic": "musicians",
        "task_types": ["missing_birthdate"],
    }

    activity = get_editor_campaign_activity("Example", [campaign])

    assert activity["campaigns"]["all_musicians"]["opened_tasks"] == 1
    assert activity["campaigns"]["all_musicians"]["completed_tasks"] == 1


def test_campaign_activity_is_unavailable_when_wikidata_fails(
    client,
    monkeypatch,
):
    sign_in(client)
    save_tasks([make_task("Q45")])
    record_visit("Example", "Q45")

    def fail_get(*args, **kwargs):
        raise requests.ConnectionError("Wikidata is unavailable")

    monkeypatch.setattr("services.contributions.requests.get", fail_get)

    response = client.get("/api/tasks/campaigns")

    assert response.status_code == 200
    activity = musicians_campaign(response.get_json())["activity"]
    assert activity["available"] is False
    assert activity["opened_tasks"] is None
    assert activity["completed_tasks"] is None


def test_campaign_activity_caps_recent_visit_candidates(
    client,
    monkeypatch,
    temp_db,
):
    sign_in(client)
    now = datetime.now(timezone.utc).isoformat()
    tasks = [make_task(f"Q{10000 + index}") for index in range(501)]
    save_tasks(tasks)

    conn = sqlite3.connect(temp_db)
    conn.executemany(
        """
        INSERT INTO scout_visits (username, qid, first_seen)
        VALUES (?, ?, ?)
        """,
        [("Example", task["qid"], now) for task in tasks],
    )
    conn.commit()
    conn.close()

    monkeypatch.setattr(
        "services.contributions.requests.get",
        lambda *args, **kwargs: FakeResponse([]),
    )

    response = client.get("/api/tasks/campaigns")

    assert response.status_code == 200
    activity = musicians_campaign(response.get_json())["activity"]
    assert activity["opened_tasks"] == 500
    assert activity["completed_tasks"] == 0
    assert activity["truncated"] is True
