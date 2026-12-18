import json
from contextlib import closing

from database.db import BASE_DIR, ensure_schema, get_connection
from services.campaign_dates import normalize_campaign_dates
from services.property_catalog import campaign_task_types_are_valid


SEED_FILE = BASE_DIR / "data" / "seed_campaigns.json"
MAX_CAMPAIGN_EVENT_LENGTH = 120


def _load_campaigns():
    with SEED_FILE.open(encoding="utf-8") as seed_file:
        campaigns = json.load(seed_file)

    if not isinstance(campaigns, list):
        raise ValueError("Campaign seed data must be a JSON array")

    seen_ids = set()
    for campaign in campaigns:
        if not isinstance(campaign, dict):
            raise ValueError("Each campaign seed entry must be an object")
        required_fields = (
            "id",
            "name",
            "description",
            "country",
            "geographic_scope",
            "topic",
            "status",
            "task_types",
        )
        if any(
            not isinstance(campaign.get(field), str) or not campaign[field]
            for field in required_fields[:-1]
        ):
            raise ValueError("Campaign seed entries must include all metadata fields")
        event = campaign.get("event")
        if event is not None and (
            not isinstance(event, str)
            or not event.strip()
            or event != event.strip()
            or len(event) > MAX_CAMPAIGN_EVENT_LENGTH
        ):
            raise ValueError(
                f"Campaign '{campaign.get('id')}' has invalid event metadata"
            )
        try:
            campaign["start_date"], campaign["end_date"] = normalize_campaign_dates(
                campaign.get("start_date"),
                campaign.get("end_date"),
            )
        except ValueError as exc:
            raise ValueError(
                f"Campaign '{campaign['id']}' has invalid schedule dates: {exc}"
            ) from exc
        task_types = campaign.get("task_types")
        if (
            not isinstance(task_types, list)
            or not task_types
            or any(
                not isinstance(task_type, str) or not task_type
                for task_type in task_types
            )
            or len(task_types) != len(set(task_types))
        ):
            raise ValueError("Campaign task types must be a non-empty, unique string list")
        if campaign["id"] in seen_ids:
            raise ValueError(f"Duplicate campaign ID in seed data: {campaign['id']}")
        seen_ids.add(campaign["id"])
        if campaign["status"] not in {"draft", "published", "unpublished", "archived"}:
            raise ValueError(f"Invalid campaign status: {campaign['status']}")

    if not campaign_task_types_are_valid(campaigns):
        raise ValueError("A campaign uses a task type that is not applicable")

    return campaigns


def seed_campaigns():
    """Import the canonical campaign seed data without creating duplicates."""
    campaigns = _load_campaigns()
    ensure_schema()

    with closing(get_connection()) as conn:
        with conn:
            for position, campaign in enumerate(campaigns):
                inserted = conn.execute(
                    """
                    INSERT INTO campaigns (
                        id, name, description, country, geographic_scope, topic,
                        event, start_date, end_date, image_url, status, position
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO NOTHING
                    """,
                    (
                        campaign["id"],
                        campaign["name"],
                        campaign["description"],
                        campaign["country"],
                        campaign["geographic_scope"],
                        campaign["topic"],
                        campaign.get("event"),
                        campaign["start_date"],
                        campaign["end_date"],
                        campaign.get("image_url"),
                        campaign["status"],
                        position,
                    ),
                )
                if inserted.rowcount:
                    conn.executemany(
                        """
                        INSERT INTO campaign_task_types (campaign_id, task_type, position)
                        VALUES (?, ?, ?)
                        """,
                        [
                            (campaign["id"], task_type, task_position)
                            for task_position, task_type in enumerate(campaign["task_types"])
                        ],
                    )

    return len(campaigns), sum(len(c["task_types"]) for c in campaigns)


def main():
    campaign_count, task_type_count = seed_campaigns()
    print(
        f"Imported {campaign_count} campaigns "
        f"with {task_type_count} task-type assignments."
    )


if __name__ == "__main__":
    main()
