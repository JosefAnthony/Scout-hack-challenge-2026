import json
import logging
from datetime import datetime, timezone

from database.db import get_connection, ensure_schema
from services.property_catalog import campaign_task_types_are_valid

logger = logging.getLogger(__name__)

DEFAULT_CAMPAIGNS = [
    {
        "id": "nigerian_musicians",
        "name": "Nigerian Musicians",
        "description": "Help document Nigerian musicians by adding missing birth dates and music genres.",
        "country": "nigeria",
        "geographic_scope": "Nigeria",
        "topic": "musicians",
        "task_types": ["missing_genre", "missing_birthdate"],
    },
    {
        "id": "african_writers",
        "name": "African Writers",
        "description": "Improve records for writers, starting with missing birth dates and descriptions in Ghana.",
        "country": "ghana",
        "geographic_scope": "Ghana",
        "topic": "writers",
        "task_types": ["missing_birthdate", "missing_description"],
    },
    {
        "id": "politicians_cleanup",
        "name": "African Politicians Cleanup",
        "description": "Strengthen Kenyan politicians' Wikidata records with descriptions and referenced statements.",
        "country": "kenya",
        "geographic_scope": "Kenya",
        "topic": "politicians",
        "task_types": ["missing_description", "missing_reference"],
    },
    {
        "id": "women_in_science",
        "name": "African Women in Science",
        "description": "Close important data gaps for women in science across the African continent.",
        "country": "africa",
        "geographic_scope": "Across Africa",
        "topic": "women_scientists",
        "task_types": ["missing_birthdate", "missing_description", "missing_reference"],
    },
]


def _now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _row_to_campaign(row):
    return {
        "id": row["id"],
        "name": row["name"],
        "description": row["description"],
        "country": row["country"],
        "geographic_scope": row["geographic_scope"],
        "topic": row["topic"],
        "task_types": json.loads(row["task_types"]),
        "status": row["status"],
        "published_at": row["published_at"],
        "published_by": row["published_by"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _seed_default_campaigns(conn):
    now = _now_iso()
    for campaign in DEFAULT_CAMPAIGNS:
        conn.execute("""
            INSERT OR IGNORE INTO campaigns (
                id, name, description, country, geographic_scope, topic,
                task_types, status, published_at, published_by, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'published', ?, ?, ?, ?)
        """, (
            campaign["id"],
            campaign["name"],
            campaign["description"],
            campaign["country"],
            campaign["geographic_scope"],
            campaign["topic"],
            json.dumps(campaign["task_types"]),
            now,
            "system",
            now,
            now,
        ))
    conn.commit()


def get_campaigns(status=None):
    ensure_schema()
    conn = get_connection()
    try:
        query = "SELECT * FROM campaigns"
        params = []
        if status:
            query += " WHERE status = ?"
            params.append(status)
        query += " ORDER BY name COLLATE NOCASE"
        rows = conn.execute(query, params).fetchall()
        if not rows:
            _seed_default_campaigns(conn)
            rows = conn.execute(query, params).fetchall()
        return [_row_to_campaign(row) for row in rows]
    finally:
        conn.close()


def get_campaign(campaign_id):
    ensure_schema()
    conn = get_connection()
    try:
        row = conn.execute("SELECT * FROM campaigns WHERE id = ?", (campaign_id,)).fetchone()
        if not row:
            return None
        return _row_to_campaign(row)
    finally:
        conn.close()


def publish_campaign(campaign_id, publisher):
    ensure_schema()
    conn = get_connection()
    try:
        now = _now_iso()
        campaign = get_campaign(campaign_id)
        if not campaign:
            raise ValueError(f"Campaign not found: {campaign_id}")

        if campaign["status"] == "published":
            raise ValueError(f"Campaign already published: {campaign_id}")

        if not campaign_task_types_are_valid([campaign]):
            raise ValueError("Campaign uses invalid task types")

        required_fields = ["name", "description", "country", "topic", "task_types"]
        for field in required_fields:
            if not campaign.get(field):
                raise ValueError(f"Missing required field: {field}")

        conn.execute("""
            UPDATE campaigns
            SET status = 'published',
                published_at = ?,
                published_by = ?,
                updated_at = ?
            WHERE id = ?
        """, (now, publisher, now, campaign_id))
        conn.commit()
        logger.info("Campaign %s published by %s", campaign_id, publisher)
        return get_campaign(campaign_id)
    finally:
        conn.close()


def create_campaign(campaign_data, creator):
    ensure_schema()
    conn = get_connection()
    try:
        now = _now_iso()
        campaign_id = campaign_data.get("id")
        if not campaign_id:
            raise ValueError("Campaign ID is required")

        existing = get_campaign(campaign_id)
        if existing:
            raise ValueError(f"Campaign already exists: {campaign_id}")

        required_fields = ["name", "description", "country", "topic", "task_types"]
        for field in required_fields:
            if not campaign_data.get(field):
                raise ValueError(f"Missing required field: {field}")

        if not campaign_task_types_are_valid([campaign_data]):
            raise ValueError("Campaign uses invalid task types")

        conn.execute("""
            INSERT INTO campaigns (
                id, name, description, country, geographic_scope, topic,
                task_types, status, published_at, published_by, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'draft', NULL, NULL, ?, ?)
        """, (
            campaign_id,
            campaign_data["name"],
            campaign_data["description"],
            campaign_data["country"],
            campaign_data.get("geographic_scope", campaign_data["country"]),
            campaign_data["topic"],
            json.dumps(campaign_data["task_types"]),
            now,
            now,
        ))
        conn.commit()
        logger.info("Campaign %s created by %s", campaign_id, creator)
        return get_campaign(campaign_id)
    finally:
        conn.close()


def update_campaign(campaign_id, updates, updater):
    ensure_schema()
    conn = get_connection()
    try:
        campaign = get_campaign(campaign_id)
        if not campaign:
            raise ValueError(f"Campaign not found: {campaign_id}")

        if campaign["status"] == "published":
            raise ValueError("Cannot update published campaign")

        allowed_fields = {"name", "description", "country", "geographic_scope", "topic", "task_types"}
        for field in updates:
            if field not in allowed_fields:
                raise ValueError(f"Cannot update field: {field}")

        if "task_types" in updates:
            test_campaign = {**campaign, "task_types": updates["task_types"]}
            if not campaign_task_types_are_valid([test_campaign]):
                raise ValueError("Campaign uses invalid task types")

        now = _now_iso()
        set_clauses = []
        params = []
        for field, value in updates.items():
            if field == "task_types":
                set_clauses.append(f"{field} = ?")
                params.append(json.dumps(value))
            else:
                set_clauses.append(f"{field} = ?")
                params.append(value)

        set_clauses.append("updated_at = ?")
        params.append(now)
        params.append(campaign_id)

        conn.execute(f"""
            UPDATE campaigns
            SET {", ".join(set_clauses)}
            WHERE id = ?
        """, params)
        conn.commit()
        logger.info("Campaign %s updated by %s", campaign_id, updater)
        return get_campaign(campaign_id)
    finally:
        conn.close()
