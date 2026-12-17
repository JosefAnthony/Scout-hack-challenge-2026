import re
import sqlite3

import pytest

from services.cache_service import (
    get_task_ids,
    link_combo_tasks,
    make_search_key,
    save_tasks,
)
from services.campaigns import validate_campaign_update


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


def test_maintainer_sees_cached_task_estimate_with_staleness_note(client):
    sign_in(client, "Trusted Editor")
    task = {
        "qid": "Q900001",
        "label": "Cached musician",
        "country": "Nigeria",
        "topic": "musicians",
        "taskType": "missing_genre",
        "message": "Missing genre",
        "action": "Add a sourced genre",
        "property": "Genre",
        "difficulty": "intermediate",
        "wikidataUrl": "https://www.wikidata.org/entity/Q900001",
    }
    save_tasks([task])
    key = make_search_key("Nigeria", "musicians", "missing_genre")
    link_combo_tasks(key, get_task_ids([task]))

    response = client.get("/campaigns/manage")

    assert response.status_code == 200
    assert b"About 1 available task" in response.data
    assert b"cached estimate; counts may change as Scout refreshes Wikidata" in response.data


def test_campaign_management_requires_csrf_token(client):
    sign_in(client, "Trusted Editor")
    page = client.get("/campaigns/manage")
    assert re.search(rb'name="csrf_token" value="[^"]+"', page.data)

    response = client.post(
        "/campaigns/manage/nigerian_musicians/publication",
        data={"published": "0"},
    )
    assert response.status_code == 400


def test_maintainer_can_edit_campaign_and_changes_are_public(client, temp_db):
    sign_in(client, "Trusted Editor")
    edit_page = client.get("/campaigns/manage/nigerian_musicians/edit")
    assert edit_page.status_code == 200
    assert b'name="revision" value="1"' in edit_page.data

    response = client.post(
        "/campaigns/manage/nigerian_musicians/edit",
        data={
            "csrf_token": _csrf_token(client),
            "revision": "1",
            "name": "Nigerian Musicians - updated",
            "description": "Updated campaign description.",
            "country": "Nigeria",
            "geographic_scope": "Nigeria",
            "start_date": "2020-01-01",
            "end_date": "9999-12-31",
            "topic": "musicians",
            "task_types": ["missing_birthdate"],
        },
    )
    assert response.status_code == 302
    public_campaign = next(
        item for item in client.get("/api/tasks/campaigns").get_json()
        if item["id"] == "nigerian_musicians"
    )
    assert public_campaign["name"] == "Nigerian Musicians - updated"
    assert public_campaign["start_date"] == "2020-01-01"
    assert public_campaign["end_date"] == "9999-12-31"
    assert b"Nigerian Musicians - updated" in client.get(
        "/campaigns/nigerian_musicians"
    ).data

    conn = sqlite3.connect(temp_db)
    row = conn.execute(
        "SELECT updated_by, updated_at, revision FROM campaigns "
        "WHERE id = 'nigerian_musicians'"
    ).fetchone()
    conn.close()
    assert row[0] == "Trusted Editor"
    assert row[1]
    assert row[2] == 2


def test_campaign_edit_rejects_stale_revision_without_overwriting(client):
    sign_in(client, "Trusted Editor")
    client.get("/campaigns/manage/nigerian_musicians/edit")
    values = {
        "csrf_token": _csrf_token(client),
        "revision": "1",
        "name": "First saved name",
        "description": "First saved description.",
        "country": "Nigeria",
        "geographic_scope": "Nigeria",
        "topic": "musicians",
        "task_types": ["missing_birthdate"],
    }
    assert client.post(
        "/campaigns/manage/nigerian_musicians/edit", data=values
    ).status_code == 302
    stale = client.post(
        "/campaigns/manage/nigerian_musicians/edit",
        data={**values, "name": "Stale edit"},
    )
    assert stale.status_code == 409
    assert b"Your changes were not saved" in stale.data


def test_campaign_update_validation_rejects_invalid_configuration():
    with pytest.raises(ValueError, match="only be selected once"):
        validate_campaign_update({
            "name": "Valid campaign",
            "description": "A valid description.",
            "country": "Nigeria",
            "geographic_scope": "Nigeria",
            "topic": "musicians",
            "task_types": ["missing_birthdate", "missing_birthdate"],
        })


@pytest.mark.parametrize("topic", ["all", "unsupported_topic"])
def test_campaign_validation_requires_a_supported_topic(topic):
    with pytest.raises(ValueError, match="supported topic"):
        validate_campaign_update({
            "name": "Valid campaign",
            "description": "A valid description.",
            "country": "Nigeria",
            "geographic_scope": "Nigeria",
            "topic": topic,
            "task_types": ["missing_birthdate"],
        })


def test_campaign_validation_normalizes_optional_schedule_dates():
    values = {
        "name": "Scheduled campaign",
        "description": "A campaign with date metadata.",
        "country": "Nigeria",
        "geographic_scope": "Nigeria",
        "topic": "musicians",
        "task_types": ["missing_birthdate"],
    }

    cleaned = validate_campaign_update({
        **values,
        "start_date": "2026-01-01",
        "end_date": "2026-12-31",
    })
    assert cleaned["start_date"] == "2026-01-01"
    assert cleaned["end_date"] == "2026-12-31"

    unscheduled = validate_campaign_update(values)
    assert unscheduled["start_date"] is None
    assert unscheduled["end_date"] is None


@pytest.mark.parametrize(
    ("dates", "message"),
    [
        ({"start_date": "2026-02-30"}, "valid date"),
        ({"start_date": "15/12/2026"}, "YYYY-MM-DD"),
        (
            {"start_date": "2026-12-31", "end_date": "2026-12-30"},
            "on or after start date",
        ),
    ],
)
def test_campaign_validation_rejects_invalid_schedule_dates(dates, message):
    with pytest.raises(ValueError, match=message):
        validate_campaign_update({
            "name": "Invalid schedule",
            "description": "A campaign with invalid dates.",
            "country": "Nigeria",
            "geographic_scope": "Nigeria",
            "topic": "musicians",
            "task_types": ["missing_birthdate"],
            **dates,
        })


def test_campaign_edit_topic_selector_only_lists_supported_topics(client):
    sign_in(client, "Trusted Editor")

    form = client.get("/campaigns/manage/nigerian_musicians/edit")

    assert form.status_code == 200
    assert b'<option value="" disabled' in form.data
    assert b">All topics<" not in form.data
    assert b'value="musicians"' in form.data


def test_campaign_edit_rejects_an_unsupported_topic(client):
    sign_in(client, "Trusted Editor")
    client.get("/campaigns/manage/nigerian_musicians/edit")

    response = client.post(
        "/campaigns/manage/nigerian_musicians/edit",
        data={
            "csrf_token": _csrf_token(client),
            "revision": "1",
            "name": "Nigerian Musicians",
            "description": "Campaign description.",
            "country": "Nigeria",
            "geographic_scope": "Nigeria",
            "topic": "unsupported_topic",
            "task_types": ["missing_birthdate"],
        },
    )

    assert response.status_code == 400
    assert b"Select a supported topic." in response.data


def test_maintainer_can_publish_a_valid_draft_campaign(client, temp_db):
    sign_in(client, "Trusted Editor")
    client.get("/campaigns/manage")
    conn = sqlite3.connect(temp_db)
    conn.execute(
        "UPDATE campaigns SET status = 'draft', is_published = 0 WHERE id = 'politicians_cleanup'"
    )
    conn.commit()
    conn.close()

    response = client.post(
        "/campaigns/manage/politicians_cleanup/publication",
        data={"csrf_token": _csrf_token(client), "published": "1"},
    )

    assert response.status_code == 302
    public = client.get("/api/tasks/campaigns").get_json()
    campaign = next(item for item in public if item["id"] == "politicians_cleanup")
    assert campaign["status"] == "published"
    assert client.get("/campaigns/politicians_cleanup").status_code == 200

    conn = sqlite3.connect(temp_db)
    stored = conn.execute(
        "SELECT status, is_published FROM campaigns "
        "WHERE id = 'politicians_cleanup'"
    ).fetchone()
    history = conn.execute(
        "SELECT action, actor_username, changed_at "
        "FROM campaign_publication_history "
        "WHERE campaign_id = 'politicians_cleanup' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    conn.close()

    assert stored == ("published", 1)
    assert history[0] == "published"
    assert history[1] == "Trusted Editor"
    assert history[2]


def test_campaign_preview_is_maintainer_only_and_not_indexed(client):
    assert client.get("/campaigns/manage/nigerian_musicians/preview").status_code == 302
    sign_in(client, "Trusted Editor")

    response = client.get("/campaigns/manage/nigerian_musicians/preview")

    assert response.status_code == 200
    assert response.headers["X-Robots-Tag"] == "noindex, nofollow, noarchive"
    assert response.headers["Cache-Control"] == "private, no-store"
    assert b"Preview only" in response.data
    assert b"Illustrative sample" in response.data


def test_campaign_preview_can_render_unsaved_valid_edits(client):
    sign_in(client, "Trusted Editor")
    client.get("/campaigns/manage/nigerian_musicians/edit")

    response = client.post(
        "/campaigns/manage/nigerian_musicians/preview",
        data={
            "csrf_token": _csrf_token(client),
            "revision": "1",
            "name": "Preview name",
            "description": "Preview description.",
            "country": "Nigeria",
            "geographic_scope": "Nigeria",
            "topic": "musicians",
            "task_types": ["missing_birthdate"],
        },
    )

    assert response.status_code == 200
    assert b"Preview name" in response.data
    assert b"Preview description." in response.data



def test_campaign_management_navigation_is_only_shown_to_maintainers(client):
    public_paths = ["/", "/campaigns", "/campaigns/nigerian_musicians", "/auth/help"]

    for path in public_paths:
        response = client.get(path)
        assert response.status_code == 200
        assert b'href="/campaigns"' in response.data
        assert b'href="/campaigns/manage"' not in response.data

    sign_in(client, "Regular Editor")
    for path in [*public_paths, "/contributions"]:
        response = client.get(path)
        assert response.status_code == 200
        assert b'href="/campaigns"' in response.data
        assert b'href="/campaigns/manage"' not in response.data

    sign_in(client, "Trusted Editor")
    for path in [*public_paths, "/contributions"]:
        response = client.get(path)
        assert response.status_code == 200
        assert b'href="/campaigns"' in response.data
        assert b'href="/campaigns/manage"' in response.data

def test_maintainer_can_save_a_private_campaign_draft(client, temp_db):
    sign_in(client, "Trusted Editor")
    form = client.get("/campaigns/manage/new")

    assert form.status_code == 200
    assert b'name="action" value="draft"' in form.data
    assert b'name="action" value="publish"' in form.data
    assert b"Save as draft" in form.data
    assert b"Save and publish" in form.data
    assert b'name="image_url"' in form.data
    assert b"upload.wikimedia.org" in form.data
    assert b"1200 x 400" in form.data
    assert b'name="start_date" type="date"' in form.data
    assert b'name="end_date" type="date"' in form.data
    assert b"end date remains active through that day" in form.data

    response = client.post(
        "/campaigns/manage/new",
        data={
            "csrf_token": _csrf_token(client),
            "name": "New Draft Campaign",
            "description": "A draft campaign for Nigerian musicians.",
            "country": "Nigeria",
            "geographic_scope": "Nigeria",
            "start_date": "2026-01-01",
            "end_date": "9999-12-31",
            "image_url": "https://upload.wikimedia.org/wikipedia/commons/thumb/a/a9/Example.jpg/1200px-Example.jpg",
            "topic": "musicians",
            "task_types": ["missing_birthdate"],
        },
        follow_redirects=True,
    )

    assert response.status_code == 200
    assert b"Draft saved: New Draft Campaign" in response.data
    assert b"Campaign dashboard" in response.data
    assert b'id="campaign-new_draft_campaign"' in response.data

    public_campaign_ids = {
        campaign["id"] for campaign in client.get("/api/tasks/campaigns").get_json()
    }
    assert "new_draft_campaign" not in public_campaign_ids
    assert client.get("/campaigns/new_draft_campaign").status_code == 404
    assert client.get("/api/tasks/campaign/new_draft_campaign").status_code == 404

    conn = sqlite3.connect(temp_db)
    campaign = conn.execute(
        "SELECT name, status, is_published, updated_by, revision, image_url, "
        "start_date, end_date FROM campaigns WHERE id = 'new_draft_campaign'"
    ).fetchone()
    task_types = conn.execute(
        "SELECT task_type FROM campaign_task_types "
        "WHERE campaign_id = 'new_draft_campaign' ORDER BY position"
    ).fetchall()
    conn.close()
    assert campaign == (
        "New Draft Campaign",
        "draft",
        0,
        "Trusted Editor",
        1,
        "https://upload.wikimedia.org/wikipedia/commons/thumb/a/a9/Example.jpg/1200px-Example.jpg",
        "2026-01-01",
        "9999-12-31",
    )
    assert task_types == [("missing_birthdate",)]


def test_invalid_campaign_image_url_is_not_persisted(client, temp_db):
    sign_in(client, "Trusted Editor")
    client.get("/campaigns/manage/new")

    response = client.post(
        "/campaigns/manage/new",
        data={
            "csrf_token": _csrf_token(client),
            "name": "Bad Image Campaign",
            "description": "Should not be saved.",
            "country": "Nigeria",
            "geographic_scope": "Nigeria",
            "image_url": "https://example.com/banner.jpg",
            "topic": "musicians",
            "task_types": ["missing_birthdate"],
        },
    )

    assert response.status_code == 400
    assert b"upload.wikimedia.org" in response.data
    conn = sqlite3.connect(temp_db)
    campaign_count = conn.execute(
        "SELECT COUNT(*) FROM campaigns WHERE id LIKE 'bad_image_campaign%'"
    ).fetchone()[0]
    conn.close()
    assert campaign_count == 0


def test_invalid_campaign_draft_is_not_persisted(client, temp_db):
    sign_in(client, "Trusted Editor")
    client.get("/campaigns/manage/new")

    response = client.post(
        "/campaigns/manage/new",
        data={
            "csrf_token": _csrf_token(client),
            "name": "Invalid Draft",
            "description": "This campaign should not be saved.",
            "country": "Not a real country",
            "geographic_scope": "Somewhere",
            "topic": "musicians",
            "task_types": ["missing_birthdate"],
        },
    )

    assert response.status_code == 400
    assert b"Scout recognizes" in response.data
    conn = sqlite3.connect(temp_db)
    campaign_count = conn.execute(
        "SELECT COUNT(*) FROM campaigns WHERE id LIKE 'invalid_draft%'"
    ).fetchone()[0]
    conn.close()
    assert campaign_count == 0


def test_maintainer_can_publish_campaign_during_creation(client, temp_db):
    sign_in(client, "Trusted Editor")
    client.get("/campaigns/manage/new")

    response = client.post(
        "/campaigns/manage/new",
        data={
            "csrf_token": _csrf_token(client),
            "name": "Published On Create",
            "description": "Created and published immediately.",
            "country": "Nigeria",
            "geographic_scope": "Nigeria",
            "topic": "musicians",
            "task_types": ["missing_birthdate"],
            "action": "publish",
        },
        follow_redirects=True,
    )

    assert response.status_code == 200
    assert b"Campaign published: Published On Create." in response.data
    assert b"public campaigns page" in response.data

    public_campaign_ids = {
        campaign["id"] for campaign in client.get("/api/tasks/campaigns").get_json()
    }
    assert "published_on_create" in public_campaign_ids
    assert client.get("/campaigns/published_on_create").status_code == 200
    api_response = client.get("/api/tasks/campaign/published_on_create")
    assert api_response.status_code == 200

    conn = sqlite3.connect(temp_db)
    campaign = conn.execute(
        "SELECT status, is_published, updated_by FROM campaigns WHERE id = 'published_on_create'"
    ).fetchone()
    history = conn.execute(
        "SELECT action, actor_username FROM campaign_publication_history WHERE campaign_id = 'published_on_create'"
    ).fetchall()
    campaign_count = conn.execute(
        "SELECT COUNT(*) FROM campaigns WHERE id = 'published_on_create'"
    ).fetchone()[0]
    conn.close()
    assert campaign == ("published", 1, "Trusted Editor")
    assert history == [("published", "Trusted Editor")]
    assert campaign_count == 1


def test_publish_on_create_rejects_invalid_configuration_without_persisting(client, temp_db):
    sign_in(client, "Trusted Editor")
    client.get("/campaigns/manage/new")

    response = client.post(
        "/campaigns/manage/new",
        data={
            "csrf_token": _csrf_token(client),
            "name": "Invalid Publish",
            "description": "Should not be saved.",
            "country": "Not a real country",
            "geographic_scope": "Somewhere",
            "topic": "musicians",
            "task_types": ["missing_birthdate"],
            "action": "publish",
        },
    )

    assert response.status_code == 400
    conn = sqlite3.connect(temp_db)
    campaign_count = conn.execute(
        "SELECT COUNT(*) FROM campaigns WHERE id LIKE 'invalid_publish%'"
    ).fetchone()[0]
    conn.close()
    assert campaign_count == 0

def test_campaign_detail_shows_banner_fallback(client):
    response = client.get('/campaigns/nigerian_musicians')
    assert response.status_code == 200
    assert b'campaign-image-frame' in response.data
    assert b'Scout campaign' in response.data
    assert b'data-campaign-image-fallback' in response.data
    assert b'<img class="campaign-image"' not in response.data


def test_campaign_preview_shows_configured_banner(client):
    sign_in(client, "Trusted Editor")
    client.get("/campaigns/manage/nigerian_musicians/edit")

    response = client.post(
        "/campaigns/manage/nigerian_musicians/preview",
        data={
            "csrf_token": _csrf_token(client),
            "revision": "1",
            "name": "Preview name",
            "description": "Preview description.",
            "country": "Nigeria",
            "geographic_scope": "Nigeria",
            "image_url": "https://upload.wikimedia.org/wikipedia/commons/a/a9/Example.jpg",
            "topic": "musicians",
            "task_types": ["missing_birthdate"],
        },
    )

    assert response.status_code == 200
    assert b'campaign-image-frame' in response.data
    assert b'https://upload.wikimedia.org/wikipedia/commons/a/a9/Example.jpg' in response.data
    assert b'Campaign banner for Preview name' in response.data


def test_campaign_edit_form_loads_current_saved_values(client, temp_db):
    sign_in(client, "Trusted Editor")
    assert client.get("/campaigns/manage/nigerian_musicians/edit").status_code == 200
    conn = sqlite3.connect(temp_db)
    conn.execute(
        """
        UPDATE campaigns
        SET name = ?, description = ?, geographic_scope = ?,
            start_date = ?, end_date = ?, image_url = ?,
            is_published = 0, status = 'unpublished'
        WHERE id = 'nigerian_musicians'
        """,
        (
            "Saved Campaign Title",
            "Saved campaign description.",
            "West Africa focus",
            "2026-03-01",
            "2026-04-15",
            "https://upload.wikimedia.org/wikipedia/commons/a/a9/Example.jpg",
        ),
    )
    conn.commit()
    conn.close()

    response = client.get("/campaigns/manage/nigerian_musicians/edit")

    assert response.status_code == 200
    assert b'value="Saved Campaign Title"' in response.data
    assert b"Saved campaign description." in response.data
    assert b'value="West Africa focus"' in response.data
    assert b'value="2026-03-01"' in response.data
    assert b'value="2026-04-15"' in response.data
    assert (
        b'value="https://upload.wikimedia.org/wikipedia/commons/a/a9/Example.jpg"'
        in response.data
    )
    assert b'value="missing_birthdate"' in response.data
    assert b'name="revision" value="1"' in response.data


def test_campaign_edit_form_has_clear_not_found_handling(client):
    sign_in(client, "Trusted Editor")

    missing = client.get("/campaigns/manage/campaign_that_does_not_exist/edit")

    assert missing.status_code == 404


def test_campaign_edit_rejects_post_without_csrf_token(client):
    sign_in(client, "Trusted Editor")
    client.get("/campaigns/manage/nigerian_musicians/edit")

    response = client.post(
        "/campaigns/manage/nigerian_musicians/edit",
        data={
            "revision": "1",
            "name": "Should not save",
            "description": "Missing CSRF token.",
            "country": "Nigeria",
            "geographic_scope": "Nigeria",
            "topic": "musicians",
            "task_types": ["missing_birthdate"],
        },
    )

    assert response.status_code == 400



def _title_description_payload(**overrides):
    payload = {
        "name": "Valid campaign title",
        "description": "A valid campaign description.",
        "country": "Nigeria",
        "geographic_scope": "Nigeria",
        "topic": "musicians",
        "task_types": ["missing_birthdate"],
    }
    payload.update(overrides)
    return payload


def test_campaign_validation_accepts_title_and_description_at_length_limits():
    cleaned = validate_campaign_update(_title_description_payload(
        name="  " + "t" * 120 + "  ", description="d" * 1000,
    ))
    assert cleaned["name"] == "t" * 120
    assert cleaned["description"] == "d" * 1000


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("name", "", "Name is required."),
        ("name", "   ", "Name is required."),
        ("name", "t" * 121, "Name must be 120 characters or fewer."),
        ("description", "", "Description is required."),
        ("description", "d" * 1001, "Description must be 1000 characters or fewer."),
    ],
)
def test_campaign_validation_rejects_invalid_title_and_description(
    field, value, message
):
    with pytest.raises(ValueError, match=re.escape(message)) as excinfo:
        validate_campaign_update(_title_description_payload(**{field: value}))
    assert excinfo.value.field == field


def test_invalid_title_shows_field_feedback_and_keeps_entered_values(
    client, temp_db
):
    sign_in(client, "Trusted Editor")
    client.get("/campaigns/manage/new")

    response = client.post(
        "/campaigns/manage/new",
        data={
            "csrf_token": _csrf_token(client),
            **_title_description_payload(
                name="   ", description="Description that should be kept.",
            ),
        },
    )

    assert response.status_code == 400
    assert b'id="campaign-name-error"' in response.data
    assert b"Name is required." in response.data
    assert b'aria-invalid="true" aria-describedby="campaign-name-error"' in response.data
    assert b">Description that should be kept.</textarea>" in response.data
    assert b'id="campaign-description-error"' not in response.data

    conn = sqlite3.connect(temp_db)
    campaign_count = conn.execute(
        "SELECT COUNT(*) FROM campaigns WHERE description = "
        "'Description that should be kept.'"
    ).fetchone()[0]
    conn.close()
    assert campaign_count == 0


def test_invalid_description_edit_keeps_values_and_does_not_save(client, temp_db):
    sign_in(client, "Trusted Editor")
    client.get("/campaigns/manage/nigerian_musicians/edit")
    too_long = "d" * 1001

    response = client.post(
        "/campaigns/manage/nigerian_musicians/edit",
        data={
            "csrf_token": _csrf_token(client),
            "revision": "1",
            **_title_description_payload(
                name="Edited title kept", description=too_long,
            ),
        },
    )

    assert response.status_code == 400
    assert b'id="campaign-description-error"' in response.data
    assert b"Description must be 1000 characters or fewer." in response.data
    assert b'value="Edited title kept"' in response.data
    assert too_long.encode() + b"</textarea>" in response.data

    conn = sqlite3.connect(temp_db)
    row = conn.execute(
        "SELECT name, revision FROM campaigns WHERE id = 'nigerian_musicians'"
    ).fetchone()
    conn.close()
    assert row[0] != "Edited title kept"
    assert row[1] == 1
