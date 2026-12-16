import json
import sqlite3
from pathlib import Path

from database.seed_campaigns import seed_campaigns
from services.campaigns import (
    get_campaign_by_id,
    get_campaign_country_label,
    get_campaign_country_options,
    get_campaigns,
    validate_campaign_update,
)


ROOT = Path(__file__).resolve().parent.parent


def test_campaign_import_is_repeatable_and_preserves_seed_configuration(temp_db):
    with (ROOT / "data" / "seed_campaigns.json").open(encoding="utf-8") as seed_file:
        expected = json.load(seed_file)

    for campaign in expected:
        campaign["event"] = None
    first_import = get_campaigns()
    assert first_import == expected

    assert seed_campaigns() == (4, 9)
    assert get_campaigns() == first_import

    conn = sqlite3.connect(temp_db)
    campaign_count = conn.execute("SELECT COUNT(*) FROM campaigns").fetchone()[0]
    task_type_count = conn.execute(
        "SELECT COUNT(*) FROM campaign_task_types"
    ).fetchone()[0]
    conn.close()

    assert campaign_count == 4
    assert task_type_count == 9


def test_campaign_status_filter_is_database_backed(temp_db):
    assert {c["status"] for c in get_campaigns()} == {
        "published", "draft", "archived"
    }
    assert [c["id"] for c in get_campaigns(status="published")] == [
        "nigerian_musicians", "african_writers"
    ]
    assert [c["id"] for c in get_campaigns(status="draft")] == [
        "politicians_cleanup"
    ]
    assert get_campaigns(status="unpublished") == []




def test_campaign_import_preserves_maintainer_edits(temp_db):
    campaign = get_campaigns()[0]
    conn = sqlite3.connect(temp_db)
    conn.execute(
        "UPDATE campaigns SET name = ?, description = ? WHERE id = ?",
        ("Maintainer version", "An edited description.", campaign["id"]),
    )
    conn.execute(
        "DELETE FROM campaign_task_types WHERE campaign_id = ?",
        (campaign["id"],),
    )
    conn.execute(
        """
        INSERT INTO campaign_task_types (campaign_id, task_type, position)
        VALUES (?, ?, 0)
        """,
        (campaign["id"], "missing_birthdate"),
    )
    conn.commit()
    conn.close()

    seed_campaigns()

    edited = next(item for item in get_campaigns() if item["id"] == campaign["id"])
    assert edited["name"] == "Maintainer version"
    assert edited["description"] == "An edited description."
    assert edited["task_types"] == ["missing_birthdate"]

def test_campaign_country_selector_uses_stable_identifiers(temp_db):
    options = get_campaign_country_options(selected="nigeria")

    all_option = next(option for option in options if option["qid"] == "ALL")
    nigeria = next(option for option in options if option["qid"] == "Q1033")

    assert all_option["name"] == "All countries"
    assert all_option["selected"] is False
    assert nigeria["name"] == "Nigeria"
    assert nigeria["selected"] is True
    assert get_campaign_country_label("Q1033") == "Nigeria"
    assert get_campaign_country_label("ALL") == "All countries"


def test_campaign_validation_saves_stable_country_identifier(temp_db):
    values = {
        "name": "Stable Country Campaign",
        "description": "A campaign with a stable country identifier.",
        "country": "Nigeria",
        "geographic_scope": "Nigeria",
        "topic": "musicians",
        "task_types": ["missing_birthdate"],
    }

    assert validate_campaign_update(values)["country"] == "Q1033"
    assert validate_campaign_update({**values, "country": "all"})["country"] == "ALL"


def test_get_campaign_by_id_returns_complete_campaign(temp_db):
    expected = next(
        campaign
        for campaign in get_campaigns(include_unpublished=True)
        if campaign["id"] == "nigerian_musicians"
    )

    campaign = get_campaign_by_id("nigerian_musicians", include_unpublished=True)

    assert campaign == expected
    assert campaign["name"] == "Nigerian Musicians"
    assert campaign["task_types"] == ["missing_genre", "missing_birthdate"]
    assert campaign["revision"] == 1
    assert "event" in campaign
    assert "start_date" in campaign
    assert "end_date" in campaign
    assert "image_url" in campaign


def test_get_campaign_by_id_returns_none_for_missing_campaign(temp_db):
    assert get_campaign_by_id("campaign_that_does_not_exist") is None
    assert get_campaign_by_id("campaign_that_does_not_exist", include_unpublished=True) is None
    assert get_campaign_by_id("") is None


def test_get_campaign_by_id_respects_publication_state(temp_db):
    get_campaigns(include_unpublished=True)
    conn = sqlite3.connect(temp_db)
    conn.execute(
        "UPDATE campaigns SET is_published = 0, status = 'unpublished' "
        "WHERE id = 'nigerian_musicians'"
    )
    conn.commit()
    conn.close()

    assert get_campaign_by_id("nigerian_musicians") is None
    hidden = get_campaign_by_id("nigerian_musicians", include_unpublished=True)
    assert hidden is not None
    assert hidden["is_published"] is False
