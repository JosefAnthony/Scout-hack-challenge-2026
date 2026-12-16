import json
import sqlite3
from pathlib import Path

import pytest

from database import seed_campaigns as seed_module
from services.campaigns import get_campaigns, validate_campaign_records


ROOT = Path(__file__).resolve().parents[1]
SEED_FILE = ROOT / "data" / "seed_campaigns.json"
CAMPAIGNS_TEMPLATE = ROOT / "templates" / "campaigns.html"


@pytest.fixture
def client(temp_db):
    import app as flask_app

    flask_app.app.config["TESTING"] = True
    with flask_app.app.test_client() as c:
        yield c


def test_missing_event_metadata_remains_valid(temp_db):
    campaigns = get_campaigns()

    assert campaigns
    assert all(campaign["event"] is None for campaign in campaigns)
    validate_campaign_records(campaigns)


def test_seed_event_metadata_is_persisted(temp_db, tmp_path, monkeypatch):
    seeds = json.loads(SEED_FILE.read_text(encoding="utf-8"))
    seeds[0]["event"] = "Wiki Mentor Africa Hackathon"
    seed_path = tmp_path / "seed_campaigns.json"
    seed_path.write_text(json.dumps(seeds), encoding="utf-8")
    monkeypatch.setattr(seed_module, "SEED_FILE", seed_path)

    seed_module.seed_campaigns()
    campaigns = {campaign["id"]: campaign for campaign in get_campaigns()}

    assert campaigns[seeds[0]["id"]]["event"] == "Wiki Mentor Africa Hackathon"
    for campaign in seeds[1:]:
        assert campaigns[campaign["id"]]["event"] is None


def test_seed_rejects_invalid_event_metadata(temp_db, tmp_path, monkeypatch):
    seeds = json.loads(SEED_FILE.read_text(encoding="utf-8"))
    seeds[0]["event"] = "   "
    seed_path = tmp_path / "seed_campaigns.json"
    seed_path.write_text(json.dumps(seeds), encoding="utf-8")
    monkeypatch.setattr(seed_module, "SEED_FILE", seed_path)

    with pytest.raises(ValueError, match="invalid event metadata"):
        seed_module.seed_campaigns()


def test_validation_accepts_event_text_and_rejects_malformed_values(temp_db):
    campaign = dict(get_campaigns()[0])

    campaign["event"] = "<script>alert(1)</script>"
    validate_campaign_records([campaign])

    for invalid in ("  padded  ", "   ", "x" * 121, 123):
        campaign["event"] = invalid
        with pytest.raises(ValueError, match="invalid event metadata"):
            validate_campaign_records([campaign])


def test_api_exposes_optional_event(client, temp_db):
    client.get("/api/tasks/campaigns")
    conn = sqlite3.connect(temp_db)
    conn.execute(
        "UPDATE campaigns SET event = ? WHERE id = 'nigerian_musicians'",
        ("Wiki Mentor Africa <Hackathon>",),
    )
    conn.commit()
    conn.close()

    campaigns = {
        campaign["id"]: campaign
        for campaign in client.get("/api/tasks/campaigns").get_json()
    }

    assert campaigns["nigerian_musicians"]["event"] == (
        "Wiki Mentor Africa <Hackathon>"
    )
    assert campaigns["african_writers"]["event"] is None


def test_campaigns_page_escapes_event_label():
    template = CAMPAIGNS_TEMPLATE.read_text(encoding="utf-8")

    assert (
        '${campaign.event ? `<div><dt>Event</dt>'
        '<dd>${escapeHtml(campaign.event)}</dd></div>` : ""}'
    ) in template
    assert "function escapeHtml(value)" in template
    assert '"<": "&lt;"' in template
