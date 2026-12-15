import csv
import io
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from database.seed_campaigns import seed_campaigns
from services.cache_service import mark_resolved, save_tasks
from services.visit_service import get_visit_map


@pytest.fixture
def client(temp_db, monkeypatch):
    monkeypatch.setenv("CAMPAIGN_MAINTAINERS", "Trusted Editor")
    seed_campaigns()
    import app as flask_app

    flask_app.app.config["TESTING"] = True
    with flask_app.app.test_client() as test_client:
        yield test_client


def sign_in(client, username):
    with client.session_transaction() as session:
        session["user"] = {
            "username": username,
            "editcount": 10,
            "editcount_site": "wikidata",
        }


def make_task(qid="Q98765"):
    return {
        "qid": qid,
        "label": "Analytics test item",
        "country": "Nigeria",
        "topic": "musicians",
        "taskType": "missing_birthdate",
        "message": "Missing date of birth",
        "action": "Add a sourced date of birth",
        "property": "Date of birth",
        "difficulty": "beginner",
        "wikidataUrl": f"https://www.wikidata.org/entity/{qid}",
    }


def test_campaign_analytics_export_is_maintainer_only(client):
    anonymous = client.get("/campaigns/manage/analytics.csv")
    assert anonymous.status_code == 302
    assert anonymous.headers["Location"].startswith("/auth/login")

    sign_in(client, "Regular Editor")
    assert client.get("/campaigns/manage/analytics.csv").status_code == 403

    sign_in(client, "Trusted Editor")
    dashboard = client.get("/campaigns/manage")
    assert b"Export 90-day CSV" in dashboard.data

    response = client.get("/campaigns/manage/analytics.csv")
    assert response.status_code == 200
    assert response.mimetype == "text/csv"
    assert response.headers["Content-Disposition"].endswith(
        'filename="campaign-analytics-90-days.csv"'
    )
    assert response.headers["Cache-Control"] == "private, no-store"
    assert response.headers["X-Robots-Tag"] == (
        "noindex, nofollow, noarchive"
    )


def test_campaign_analytics_export_contains_aggregates_only(client):
    task = make_task()
    save_tasks([task])
    mark_resolved([(task["qid"], task["taskType"])])

    campaign_page = client.get("/campaigns/nigerian_musicians")
    assert campaign_page.status_code == 200
    assert b'data-campaign-id="nigerian_musicians"' in campaign_page.data
    sign_in(client, "Trusted Editor")
    with client.session_transaction() as session:
        session["access_token"] = "test-oauth-secret"

    task_open = client.post(
        "/api/tasks/visits",
        json={
            "qid": task["qid"],
            "campaign_id": "nigerian_musicians",
        },
    )
    assert task_open.status_code == 204
    assert task["qid"] in get_visit_map("Trusted Editor")

    response = client.get("/campaigns/manage/analytics.csv")
    rows = list(csv.DictReader(io.StringIO(response.get_data(as_text=True))))
    campaign = next(
        row for row in rows
        if row["campaign_id"] == "nigerian_musicians"
    )

    assert set(campaign) == {
        "campaign_id",
        "status",
        "period_start_utc",
        "period_end_utc",
        "campaign_views",
        "task_opens",
        "task_completions",
    }
    assert campaign["campaign_views"] == "1"
    assert campaign["task_opens"] == "1"
    assert campaign["task_completions"] == "1"
    assert "Trusted Editor" not in response.get_data(as_text=True)
    assert task["qid"] not in response.get_data(as_text=True)
    assert "test-oauth-secret" not in response.get_data(as_text=True)


def test_campaign_task_open_counts_only_tasks_matching_public_campaign(client):
    task = make_task("Q98766")
    task["country"] = "Ghana"
    save_tasks([task])
    sign_in(client, "Trusted Editor")

    response = client.post(
        "/api/tasks/visits",
        json={
            "qid": task["qid"],
            "campaign_id": "nigerian_musicians",
        },
    )

    assert response.status_code == 400
    export = client.get("/campaigns/manage/analytics.csv")
    rows = list(csv.DictReader(io.StringIO(export.get_data(as_text=True))))
    campaign = next(
        row for row in rows
        if row["campaign_id"] == "nigerian_musicians"
    )
    assert campaign["task_opens"] == "0"


def test_campaign_analytics_export_prunes_aggregates_outside_retention(
    client,
    temp_db,
):
    old_date = (
        datetime.now(timezone.utc).date() - timedelta(days=100)
    ).isoformat()
    conn = sqlite3.connect(temp_db)
    conn.execute(
        """
        INSERT INTO campaign_analytics_daily (
            campaign_id, metric, metric_date, event_count
        ) VALUES (?, ?, ?, ?)
        """,
        ("nigerian_musicians", "campaign_view", old_date, 12),
    )
    conn.commit()
    conn.close()
    save_tasks([make_task("Q98767")])
    conn = sqlite3.connect(temp_db)
    conn.execute(
        "UPDATE tasks SET resolved_at = ? WHERE qid = ?",
        (f"{old_date}T12:00:00+00:00", "Q98767"),
    )
    conn.commit()
    conn.close()

    sign_in(client, "Trusted Editor")
    response = client.get("/campaigns/manage/analytics.csv")
    assert response.status_code == 200
    rows = list(csv.DictReader(io.StringIO(response.get_data(as_text=True))))
    campaign = next(
        row for row in rows
        if row["campaign_id"] == "nigerian_musicians"
    )
    assert campaign["task_completions"] == "0"

    conn = sqlite3.connect(temp_db)
    remaining = conn.execute(
        "SELECT COUNT(*) FROM campaign_analytics_daily WHERE metric_date = ?",
        (old_date,),
    ).fetchone()[0]
    conn.close()
    assert remaining == 0
