"""End-to-end checks for the campaign management foundation.

These tests exercise the acceptance path: a maintainer signs in, creates and
configures a campaign, publishes it, and the stored configuration drives public
task discovery while public browsing keeps working.
"""

import sqlite3

import pytest

from routes import tasks as tasks_routes
from services.cache_service import (
    get_task_ids,
    link_combo_tasks,
    make_search_key,
    save_tasks,
)


@pytest.fixture
def client(temp_db, monkeypatch):
    monkeypatch.setenv("CAMPAIGN_MAINTAINERS", "Trusted Editor")
    # Campaign task discovery should read the cached pool only.
    monkeypatch.setattr(
        tasks_routes, "localize_labels", lambda tasks, language=None: tasks
    )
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


def csrf_token(client):
    with client.session_transaction() as session:
        return session["campaign_manage_csrf"]


def cache_task(qid, task_type):
    task = {
        "qid": qid,
        "label": f"Cached {qid}",
        "country": "Nigeria",
        "topic": "musicians",
        "taskType": task_type,
        "message": "Missing value",
        "action": "Add a sourced value",
        "property": "Some property",
        "difficulty": "beginner",
        "wikidataUrl": f"https://www.wikidata.org/entity/{qid}",
    }
    save_tasks([task])
    key = make_search_key("Nigeria", "musicians", task_type)
    link_combo_tasks(key, get_task_ids([task]))


def test_campaign_creation_form_exposes_required_configuration(client):
    sign_in(client, "Trusted Editor")

    form = client.get("/campaigns/manage/new")

    assert form.status_code == 200
    for field in (
        "name",
        "description",
        "country",
        "geographic_scope",
        "topic",
        "task_types",
    ):
        assert f'name="{field}"'.encode() in form.data

    # Country choices come from the country catalog and save stable QIDs.
    assert b'<select name="country"' in form.data
    assert b'value="Q1033">Nigeria</option>' in form.data
    assert b'value="ALL">All countries</option>' in form.data

    # Topic and task-type choices come from the shared property catalog.
    assert b'value="musicians"' in form.data
    assert b'value="missing_birthdate"' in form.data


def test_campaign_setup_button_is_visible_to_maintainers(client):
    sign_in(client, "Trusted Editor")

    dashboard = client.get("/campaigns/manage")
    assert dashboard.status_code == 200
    assert b'href="/campaigns/manage/new"' in dashboard.data
    assert b"Create a new campaign" in dashboard.data

    campaigns_page = client.get("/campaigns")
    assert campaigns_page.status_code == 200
    assert b'href="/campaigns/manage/new"' in campaigns_page.data
    assert b"+ Create campaign" in campaigns_page.data

    sign_in(client, "Regular Editor")
    public_page = client.get("/campaigns")
    assert public_page.status_code == 200
    assert b'href="/campaigns/manage/new"' not in public_page.data
    assert b"+ Create campaign" not in public_page.data


def test_campaign_foundation_lifecycle(client, temp_db):
    # Public browsing exists before sign-in.
    assert client.get("/campaigns").status_code == 200
    assert client.get("/api/tasks/campaigns").status_code == 200

    # Management is limited to authorised maintainers.
    anonymous = client.get("/campaigns/manage")
    assert anonymous.status_code == 302
    assert anonymous.headers["Location"].startswith("/auth/login")

    sign_in(client, "Regular Editor")
    assert client.get("/campaigns/manage").status_code == 403
    assert client.get("/campaigns").status_code == 200

    # A maintainer can create and save a configured draft.
    sign_in(client, "Trusted Editor")
    assert client.get("/campaigns/manage/new").status_code == 200
    created = client.post(
        "/campaigns/manage/new",
        data={
            "csrf_token": csrf_token(client),
            "name": "Foundation Campaign",
            "description": "Created by the foundation lifecycle test.",
            "country": "Nigeria",
            "geographic_scope": "Nigeria",
            "topic": "musicians",
            "task_types": ["missing_genre", "missing_birthdate"],
        },
        follow_redirects=True,
    )
    assert created.status_code == 200
    assert b"Foundation Campaign" in created.data
    campaign_id = "foundation_campaign"

    conn = sqlite3.connect(temp_db)
    saved = conn.execute(
        "SELECT name, status, is_published FROM campaigns WHERE id = ?",
        (campaign_id,),
    ).fetchone()
    saved_types = conn.execute(
        "SELECT task_type FROM campaign_task_types "
        "WHERE campaign_id = ? ORDER BY position",
        (campaign_id,),
    ).fetchall()
    conn.close()
    assert saved == ("Foundation Campaign", "draft", 0)
    assert [row[0] for row in saved_types] == [
        "missing_genre",
        "missing_birthdate",
    ]

    # Drafts are not public and cannot generate public tasks.
    public_ids = {
        item["id"] for item in client.get("/api/tasks/campaigns").get_json()
    }
    assert campaign_id not in public_ids
    assert client.get(f"/campaigns/{campaign_id}").status_code == 404
    assert client.get(f"/api/tasks/campaign/{campaign_id}").status_code == 404

    # Publishing exposes it and the configured task types drive discovery.
    cache_task("Q800001", "missing_genre")
    cache_task("Q800002", "missing_birthdate")
    cache_task("Q800003", "missing_description")

    published = client.post(
        f"/campaigns/manage/{campaign_id}/publication",
        data={"csrf_token": csrf_token(client), "published": "1"},
    )
    assert published.status_code == 302

    public_ids = {
        item["id"] for item in client.get("/api/tasks/campaigns").get_json()
    }
    assert campaign_id in public_ids
    detail = client.get(f"/campaigns/{campaign_id}")
    assert detail.status_code == 200
    assert b"Foundation Campaign" in detail.data

    body = client.get(f"/api/tasks/campaign/{campaign_id}?limit=10").get_json()
    assert {task["taskType"] for task in body["tasks"]} == {
        "missing_genre",
        "missing_birthdate",
    }
    assert {task["qid"] for task in body["tasks"]} == {"Q800001", "Q800002"}

    # Seeded public campaigns remain available alongside the new one.
    seeded = {
        item["id"] for item in client.get("/api/tasks/campaigns").get_json()
    }
    assert {"nigerian_musicians", "african_writers"} <= seeded
    assert client.get("/campaigns/nigerian_musicians").status_code == 200
