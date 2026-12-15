import json
import sqlite3
from pathlib import Path

from database.seed_campaigns import seed_campaigns
from services.campaigns import (
    get_campaign_country_label,
    get_campaign_country_options,
    get_campaigns,
    validate_campaign_update,
)


ROOT = Path(__file__).resolve().parent.parent


def test_campaign_import_is_repeatable_and_preserves_seed_configuration(temp_db):
    with (ROOT / "data" / "seed_campaigns.json").open(encoding="utf-8") as seed_file:
        expected = json.load(seed_file)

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
