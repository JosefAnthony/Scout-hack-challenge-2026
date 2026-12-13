import os
from contextlib import closing
from datetime import datetime, timezone

from database.db import ensure_schema, get_connection
from database.seed_campaigns import seed_campaigns
from services.property_catalog import campaign_task_types_are_valid


VALID_CAMPAIGN_STATUSES = ("draft", "published", "unpublished", "archived")


def is_campaign_maintainer(username):
    if not isinstance(username, str) or not username.strip():
        return False
    maintainers = {
        name.strip().casefold()
        for name in os.environ.get("CAMPAIGN_MAINTAINERS", "").split(",")
        if name.strip()
    }
    return username.strip().casefold() in maintainers


def get_campaigns(status=None, include_unpublished=False):
    ensure_schema()
    with closing(get_connection()) as conn:
        has_campaigns = conn.execute(
            "SELECT EXISTS(SELECT 1 FROM campaigns)"
        ).fetchone()[0]
    if not has_campaigns:
        seed_campaigns()

    with closing(get_connection()) as conn:
        rows = conn.execute(
            f"""
            SELECT c.id, c.name, c.description, c.country, c.geographic_scope,
                   c.topic, c.status, c.is_published, t.task_type
            FROM campaigns AS c
            LEFT JOIN campaign_task_types AS t ON t.campaign_id = c.id
            {" " if include_unpublished else "WHERE c.is_published = 1"}
            ORDER BY c.position, t.position
            """
        ).fetchall()

    campaigns_by_id = {}
    for row in rows:
        campaign = campaigns_by_id.get(row["id"])
        if campaign is None:
            campaign = {
                "id": row["id"],
                "name": row["name"],
                "description": row["description"],
                "country": row["country"],
                "geographic_scope": row["geographic_scope"],
                "topic": row["topic"],
                "status": row["status"],
                "task_types": [],
            }
            if include_unpublished:
                campaign["is_published"] = bool(row["is_published"])
            campaigns_by_id[row["id"]] = campaign
        if row["task_type"] is not None:
            campaign["task_types"].append(row["task_type"])

    campaigns = list(campaigns_by_id.values())
    if not campaign_task_types_are_valid(campaigns):
        raise ValueError("A campaign uses a task type that is not applicable")

    if status in VALID_CAMPAIGN_STATUSES:
        campaigns = [campaign for campaign in campaigns if campaign["status"] == status]
    return campaigns


def set_campaign_publication(campaign_id, published, actor_username):
    ensure_schema()
    changed_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with closing(get_connection()) as conn:
        with conn:
            campaign = conn.execute(
                "SELECT is_published FROM campaigns WHERE id = ?",
                (campaign_id,),
            ).fetchone()
            if campaign is None:
                return None
            was_published = bool(campaign["is_published"])
            if was_published == published:
                return {"is_published": was_published, "changed": False}
            action = "published" if published else "unpublished"
            conn.execute(
                "UPDATE campaigns SET is_published = ? WHERE id = ?",
                (int(published), campaign_id),
            )
            conn.execute(
                """
                INSERT INTO campaign_publication_history
                (campaign_id, action, actor_username, changed_at)
                VALUES (?, ?, ?, ?)
                """,
                (campaign_id, action, actor_username, changed_at),
            )
            return {"is_published": published, "changed": True}


def get_campaign_publication_history():
    ensure_schema()
    with closing(get_connection()) as conn:
        rows = conn.execute(
            f"""
            SELECT h.campaign_id, c.name AS campaign_name, h.action,
                   h.actor_username, h.changed_at
            FROM campaign_publication_history AS h
            JOIN campaigns AS c ON c.id = h.campaign_id
            ORDER BY h.id DESC
            """
        ).fetchall()
    return [dict(row) for row in rows]
