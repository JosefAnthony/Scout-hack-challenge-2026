import os
import re
from contextlib import closing
from datetime import datetime, timezone
from urllib.parse import urlsplit

from database.db import ensure_schema, get_connection
from database.seed_campaigns import seed_campaigns
from services.cache_service import count_pool_tasks, make_search_key
from services.country_service import ALL_COUNTRIES, get_countries, resolve_country
from services.property_catalog import campaign_task_types_are_valid, get_topic
from services.sparql_builder import supports_all_countries


VALID_CAMPAIGN_STATUSES = ("draft", "published", "unpublished", "archived")


def get_campaign_country_options(selected=None, include_all=True):
    selected_qid = None
    resolved = resolve_country(selected)
    if resolved:
        selected_qid = resolved["qid"]

    options = []
    if include_all and supports_all_countries():
        options.append({**ALL_COUNTRIES, "selected": selected_qid == ALL_COUNTRIES["qid"]})
    options.extend({
        **country,
        "selected": selected_qid == country["qid"],
    } for country in get_countries(include_africa=True))
    return options


def is_campaign_maintainer(username):
    if not isinstance(username, str) or not username.strip():
        return False
    maintainers = {
        name.strip().casefold()
        for name in os.environ.get("CAMPAIGN_MAINTAINERS", "").split(",")
        if name.strip()
    }
    return username.strip().casefold() in maintainers


def get_campaigns(status=None, search=None, include_unpublished=False):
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
                   c.topic, c.image_url, c.status, c.is_published, c.updated_at, c.updated_by,
                   c.revision, t.task_type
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
                "image_url": row["image_url"],
                "status": row["status"],
                "task_types": [],
            }
            if include_unpublished:
                campaign["is_published"] = bool(row["is_published"])
                campaign["updated_at"] = row["updated_at"]
                campaign["updated_by"] = row["updated_by"]
                campaign["revision"] = row["revision"]
            campaigns_by_id[row["id"]] = campaign
        if row["task_type"] is not None:
            campaign["task_types"].append(row["task_type"])

    campaigns = list(campaigns_by_id.values())
    if not campaign_task_types_are_valid(campaigns):
        raise ValueError("A campaign uses a task type that is not applicable")

    if status in VALID_CAMPAIGN_STATUSES:
        campaigns = [campaign for campaign in campaigns if campaign["status"] == status]
    search_text = search.strip().casefold() if isinstance(search, str) else ""
    if search_text:
        campaigns = [
            campaign
            for campaign in campaigns
            if search_text in campaign["name"].casefold()
            or search_text in campaign["description"].casefold()
        ]
    return campaigns


def get_campaign_task_estimate(campaign):
    """Return the number of currently cached open tasks for a campaign."""
    resolved = resolve_country(campaign["country"])
    if not resolved:
        return None

    estimate = sum(
        count_pool_tasks(
            make_search_key(resolved["name"], campaign["topic"], task_type)
        )
        for task_type in campaign["task_types"]
    )
    return estimate if estimate else None


def get_campaign_country_label(value):
    resolved = resolve_country(value)
    if resolved:
        return resolved["name"]
    if isinstance(value, str) and value.strip():
        return value.strip()
    return ""


def validate_campaign_update(values):
    text_fields = {
        "name": 120,
        "description": 1000,
        "country": 100,
        "geographic_scope": 120,
        "topic": 80,
    }
    cleaned = {}
    for field, max_length in text_fields.items():
        value = values.get(field)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{field.replace('_', ' ').capitalize()} is required.")
        value = value.strip()
        if len(value) > max_length:
            raise ValueError(
                f"{field.replace('_', ' ').capitalize()} must be "
                f"{max_length} characters or fewer."
            )
        cleaned[field] = value

    # Validate topic against known topics
    if not get_topic(cleaned["topic"]):
        raise ValueError("Select a supported topic.")

    image_url = values.get("image_url", "")
    if image_url is None:
        image_url = ""
    if not isinstance(image_url, str):
        raise ValueError("Image URL must be a valid HTTPS Wikimedia image URL.")
    image_url = image_url.strip()
    if len(image_url) > 2048:
        raise ValueError("Image URL must be 2048 characters or fewer.")
    if image_url:
        try:
            parsed_url = urlsplit(image_url)
            port = parsed_url.port
        except ValueError as exc:
            raise ValueError(
                "Image URL must be a direct HTTPS JPG, PNG, or WebP image "
                "hosted on upload.wikimedia.org."
            ) from exc
        if (
            parsed_url.scheme.lower() != "https"
            or parsed_url.hostname != "upload.wikimedia.org"
            or parsed_url.username is not None
            or parsed_url.password is not None
            or port not in (None, 443)
            or parsed_url.query
            or parsed_url.fragment
            or not parsed_url.path.lower().endswith((".jpg", ".jpeg", ".png", ".webp"))
        ):
            raise ValueError(
                "Image URL must be a direct HTTPS JPG, PNG, or WebP image "
                "hosted on upload.wikimedia.org."
            )
    cleaned["image_url"] = image_url or None

    task_types = values.get("task_types")
    if not isinstance(task_types, (list, tuple)):
        raise ValueError("Select at least one task type.")
    if any(not isinstance(item, str) for item in task_types):
        raise ValueError("Task types must be valid identifiers.")
    task_types = [
        item.strip() for item in task_types if item.strip()
    ]
    if not task_types:
        raise ValueError("Select at least one task type.")
    if len(task_types) != len(set(task_types)):
        raise ValueError("Each task type can only be selected once.")
    resolved_country = resolve_country(cleaned["country"])
    if not resolved_country:
        raise ValueError("Select a country or region that Scout recognizes.")
    cleaned["country"] = resolved_country["qid"]
    if not campaign_task_types_are_valid(
        [{"topic": cleaned["topic"], "task_types": task_types}]
    ):
        raise ValueError("Select task types that apply to the selected topic.")
    cleaned["task_types"] = task_types
    return cleaned


def _slugify_campaign_id(name):
    import re
    slug = re.sub(r"[^a-z0-9]+", "_", name.casefold()).strip("_")
    return slug or "campaign"


def create_campaign(changes, creator):
    ensure_schema()
    # Ensure seed data does not create duplicates before choosing a new ID.
    get_campaigns(include_unpublished=True)
    created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    slug = _slugify_campaign_id(changes["name"])

    with closing(get_connection()) as conn:
        with conn:
            campaign_id = slug
            suffix = 2
            while conn.execute(
                "SELECT 1 FROM campaigns WHERE id = ?", (campaign_id,)
            ).fetchone():
                campaign_id = f"{slug}_{suffix}"
                suffix += 1

            position = conn.execute(
                "SELECT COALESCE(MAX(position), -1) + 1 FROM campaigns"
            ).fetchone()[0]
            conn.execute(
                """
                INSERT INTO campaigns (
                    id, name, description, country, geographic_scope, topic,
                    image_url, status, is_published, position, updated_at, updated_by, revision
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'draft', 0, ?, ?, ?, 1)
                """,
                (
                    campaign_id,
                    changes["name"],
                    changes["description"],
                    changes["country"],
                    changes["geographic_scope"],
                    changes["topic"],
                    changes.get("image_url"),
                    position,
                    created_at,
                    creator,
                ),
            )
            conn.executemany(
                """
                INSERT INTO campaign_task_types (campaign_id, task_type, position)
                VALUES (?, ?, ?)
                """,
                [
                    (campaign_id, task_type, index)
                    for index, task_type in enumerate(changes["task_types"])
                ],
            )

    return campaign_id


def update_campaign(campaign_id, expected_revision, changes, updater):
    ensure_schema()
    updated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with closing(get_connection()) as conn:
        with conn:
            current = conn.execute(
                "SELECT revision FROM campaigns WHERE id = ?", (campaign_id,)
            ).fetchone()
            if current is None:
                return None
            if current["revision"] != expected_revision:
                return {"status": "stale"}
            next_revision = expected_revision + 1
            result = conn.execute(
                """
                UPDATE campaigns
                SET name = ?, description = ?, country = ?, geographic_scope = ?,
                    topic = ?, image_url = ?, updated_at = ?, updated_by = ?, revision = ?
                WHERE id = ? AND revision = ?
                """,
                (
                    changes["name"], changes["description"], changes["country"],
                    changes["geographic_scope"], changes["topic"], changes.get("image_url"),
                    updated_at, updater, next_revision, campaign_id, expected_revision,
                ),
            )
            if result.rowcount != 1:
                return {"status": "stale"}
            conn.execute(
                "DELETE FROM campaign_task_types WHERE campaign_id = ?",
                (campaign_id,),
            )
            conn.executemany(
                """
                INSERT INTO campaign_task_types (campaign_id, task_type, position)
                VALUES (?, ?, ?)
                """,
                [
                    (campaign_id, task_type, position)
                    for position, task_type in enumerate(changes["task_types"])
                ],
            )
    return {"status": "updated", "updated_at": updated_at, "revision": next_revision}


def set_campaign_publication(campaign_id, published, actor_username):
    ensure_schema()
    changed_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with closing(get_connection()) as conn:
        with conn:
            campaign = conn.execute(
                """
                SELECT id, name, description, country, topic, status, is_published
                FROM campaigns WHERE id = ?
                """,
                (campaign_id,),
            ).fetchone()
            if campaign is None:
                return None
            was_published = bool(campaign["is_published"])
            if was_published == published:
                return {"is_published": was_published, "changed": False}
            if published:
                task_rows = conn.execute(
                    "SELECT task_type FROM campaign_task_types "
                    "WHERE campaign_id = ? ORDER BY position",
                    (campaign_id,),
                ).fetchall()
                candidate = {
                    "topic": campaign["topic"],
                    "task_types": [row["task_type"] for row in task_rows],
                }
                required = (
                    campaign["name"], campaign["description"],
                    campaign["country"], campaign["topic"],
                    candidate["task_types"],
                )
                if not all(required):
                    raise ValueError("Campaign is missing required configuration")
                if not campaign_task_types_are_valid([candidate]):
                    raise ValueError("Campaign uses invalid task types")
            action = "published" if published else "unpublished"
            conn.execute(
                "UPDATE campaigns SET is_published = ?, status = ? WHERE id = ?",
                (int(published), "published" if published else "unpublished", campaign_id),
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
