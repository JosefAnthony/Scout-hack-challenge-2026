import re
import sqlite3

import pytest


@pytest.fixture
def client(temp_db, monkeypatch):
    monkeypatch.setenv("CAMPAIGN_MAINTAINERS", "Trusted Editor")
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


def _csrf_token(client):
    with client.session_transaction() as session:
        return session["campaign_manage_csrf"]


def test_campaign_management_requires_an_authorized_maintainer(client):
    anonymous = client.get("/campaigns/manage")
    assert anonymous.status_code == 302
    assert anonymous.headers["Location"].startswith("/auth/login")

    sign_in(client, "Regular Editor")
    assert client.get("/campaigns/manage").status_code == 403
    assert client.get("/campaigns").status_code == 200


def test_maintainer_can_unpublish_and_republish_without_losing_campaign_history(
    client, temp_db,
):
    sign_in(client, "trusted editor")
    manage_page = client.get("/campaigns/manage")

    assert manage_page.status_code == 200
    assert b"Unpublish" in manage_page.data
    assert b"confirm(this.dataset.confirm)" in manage_page.data

    csrf_token = _csrf_token(client)
    campaign_id = "nigerian_musicians"
    initial_public_ids = {
        campaign["id"]
        for campaign in client.get("/api/tasks/campaigns").get_json()
    }
    assert campaign_id in initial_public_ids

    response = client.post(
        f"/campaigns/manage/{campaign_id}/publication",
        data={"csrf_token": csrf_token, "published": "0"},
    )
    assert response.status_code == 302

    public_ids = {
        campaign["id"]
        for campaign in client.get("/api/tasks/campaigns").get_json()
    }
    assert campaign_id not in public_ids
    assert client.get(f"/campaigns/{campaign_id}").status_code == 404
    assert client.get(f"/api/tasks/campaign/{campaign_id}").status_code == 404

    hidden_manage_page = client.get("/campaigns/manage")
    assert b"Nigerian Musicians" in hidden_manage_page.data
    assert b"unpublished" in hidden_manage_page.data
    assert b"Republish" in hidden_manage_page.data

    conn = sqlite3.connect(temp_db)
    campaign = conn.execute(
        "SELECT is_published FROM campaigns WHERE id = ?",
        (campaign_id,),
    ).fetchone()
    task_types = conn.execute(
        "SELECT task_type FROM campaign_task_types "
        "WHERE campaign_id = ? ORDER BY position",
        (campaign_id,),
    ).fetchall()
    history = conn.execute(
        "SELECT action, actor_username FROM campaign_publication_history "
        "WHERE campaign_id = ? ORDER BY id",
        (campaign_id,),
    ).fetchall()
    conn.close()
    assert campaign == (0,)
    assert [row[0] for row in task_types] == [
        "missing_genre",
        "missing_birthdate",
    ]
    assert history == [("unpublished", "trusted editor")]

    republish = client.post(
        f"/campaigns/manage/{campaign_id}/publication",
        data={"csrf_token": csrf_token, "published": "1"},
    )
    assert republish.status_code == 302
    restored_ids = {
        campaign["id"]
        for campaign in client.get("/api/tasks/campaigns").get_json()
    }
    assert campaign_id in restored_ids

    conn = sqlite3.connect(temp_db)
    history = conn.execute(
        "SELECT action, actor_username FROM campaign_publication_history "
        "WHERE campaign_id = ? ORDER BY id",
        (campaign_id,),
    ).fetchall()
    conn.close()
    assert history == [
        ("unpublished", "trusted editor"),
        ("published", "trusted editor"),
    ]


def test_publication_change_rejects_invalid_csrf_and_invalid_state(client):
    sign_in(client, "Trusted Editor")
    client.get("/campaigns/manage")
    csrf_token = _csrf_token(client)

    invalid_csrf = client.post(
        "/campaigns/manage/nigerian_musicians/publication",
        data={"csrf_token": "wrong-token", "published": "0"},
    )
    invalid_state = client.post(
        "/campaigns/manage/nigerian_musicians/publication",
        data={"csrf_token": csrf_token, "published": "yes"},
    )

    assert invalid_csrf.status_code == 400
    assert invalid_state.status_code == 400
    assert any(
        campaign["id"] == "nigerian_musicians"
        for campaign in client.get("/api/tasks/campaigns").get_json()
    )


def test_campaign_management_requires_csrf_token(client):
    sign_in(client, "Trusted Editor")
    page = client.get("/campaigns/manage")
    assert re.search(rb'name="csrf_token" value="[^"]+"', page.data)

    response = client.post(
        "/campaigns/manage/nigerian_musicians/publication",
        data={"published": "0"},
    )
    assert response.status_code == 400
