import logging
import os
import re
from contextlib import closing
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from database.db import ensure_schema, get_connection
from database.seed_campaigns import seed_campaigns
from services import campaign_lifecycle, task_search
from services.cache_service import count_combo_tasks_detailed, count_pool_tasks, make_search_key
from services.campaign_dates import normalize_campaign_dates
from services.contributions import (
    MAX_PAGES,
    PAGE_LIMIT,
    fetch_contributions,
)
from services.country_service import ALL_COUNTRIES, get_countries, resolve_country
from services.property_catalog import campaign_task_types_are_valid, get_topic
from services.sparql_builder import QUERY_LIMIT, supports_all_countries
from utils.fetcher import FetchError


VALID_CAMPAIGN_STATUSES = campaign_lifecycle.STATES
CAMPAIGN_TEXT_FIELD_LIMITS = {
    "name": 120,
    "description": 1000,
    "country": 100,
    "geographic_scope": 120,
    "topic": 80,
}
CAMPAIGN_ACTIVITY_WINDOW_DAYS = 90
MAX_CAMPAIGN_EVENT_LENGTH = 120
CAMPAIGN_ACTIVITY_VISIT_LIMIT = 500
CAMPAIGN_ACTIVITY_CONTRIBUTION_LIMIT = PAGE_LIMIT * MAX_PAGES
MAX_CAMPAIGN_TASK_PREVIEW = 5

logger = logging.getLogger(__name__)


class CampaignFieldError(ValueError):
    """A validation error tied to one campaign form field."""

    def __init__(self, field, message):
        super().__init__(message)
        self.field = field


def search_tasks(resolved_country, topic, task_type, limit):
    """Call the shared task engine through one replaceable service seam."""
    return task_search.search_tasks(resolved_country, topic, task_type, limit)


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
                   c.topic, c.event, c.start_date, c.end_date, c.image_url, c.status,
                   c.is_published, c.updated_at, c.updated_by,
                   c.revision, t.task_type,
                   EXISTS(
                       SELECT 1 FROM campaign_publication_history AS h
                       WHERE h.campaign_id = c.id
                   ) AS has_publication_history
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
            campaign_status = row["status"]
            if campaign_status not in VALID_CAMPAIGN_STATUSES:
                campaign_status = campaign_lifecycle.derive_campaign_state(
                    is_published=bool(row["is_published"]),
                    has_publication_history=bool(row["has_publication_history"]),
                )
            campaign = {
                "id": row["id"],
                "name": row["name"],
                "description": row["description"],
                "country": row["country"],
                "geographic_scope": row["geographic_scope"],
                "topic": row["topic"],
                "event": row["event"],
                "start_date": row["start_date"],
                "end_date": row["end_date"],
                "image_url": row["image_url"],
                "status": campaign_status,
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
    validate_campaign_records(campaigns)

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


def validate_campaign_records(campaigns):
    """Reject malformed stored campaign metadata before API or UI use."""
    for campaign in campaigns:
        if not isinstance(campaign, dict):
            raise ValueError("Campaign data contains invalid metadata.")
        campaign_id = campaign.get("id")
        if (
            not isinstance(campaign_id, str)
            or not campaign_id.strip()
            or campaign_id != campaign_id.strip()
        ):
            raise ValueError("Campaign data contains invalid metadata.")
        for field, max_length in CAMPAIGN_TEXT_FIELD_LIMITS.items():
            value = campaign.get(field)
            if (
                not isinstance(value, str)
                or not value.strip()
                or value != value.strip()
                or len(value) > max_length
            ):
                raise ValueError("Campaign data contains invalid metadata.")
        event = campaign.get("event")
        if event is not None and (
            not isinstance(event, str)
            or not event.strip()
            or event != event.strip()
            or len(event) > MAX_CAMPAIGN_EVENT_LENGTH
        ):
            raise ValueError("Campaign data contains invalid event metadata.")
        task_types = campaign.get("task_types")
        if (
            not isinstance(task_types, list)
            or not task_types
            or any(not isinstance(task_type, str) for task_type in task_types)
        ):
            raise ValueError("Campaign data contains invalid metadata.")
        try:
            normalize_campaign_dates(
                campaign.get("start_date"),
                campaign.get("end_date"),
            )
        except ValueError as exc:
            raise ValueError(
                "Campaign data contains invalid schedule dates."
            ) from exc

    if not campaign_task_types_are_valid(campaigns):
        raise ValueError("A campaign uses a task type that is not applicable")


def validate_campaign_filters(topic, scope, campaigns):
    """Return canonical selections only when they match available metadata."""
    if topic is not None and not isinstance(topic, str):
        raise ValueError("Unsupported campaign topic filter.")
    if scope is not None and not isinstance(scope, str):
        raise ValueError("Unsupported campaign geographic scope filter.")
    topic = topic.strip() if topic else None
    scope = scope.strip() if scope else None

    topics = {campaign["topic"] for campaign in campaigns}
    scopes = {campaign["geographic_scope"] for campaign in campaigns}
    if topic and topic not in topics:
        raise ValueError("Unsupported campaign topic filter.")
    if scope and scope not in scopes:
        raise ValueError("Unsupported campaign geographic scope filter.")
    return topic, scope


def _campaign_topic_label(topic):
    definition = get_topic(topic)
    if definition:
        return definition.label
    if topic == "all":
        return "All topics"
    return topic


def campaign_filter_options(campaigns):
    topics = sorted(
        {campaign["topic"] for campaign in campaigns},
        key=lambda topic: _campaign_topic_label(topic).casefold(),
    )
    scopes = sorted(
        {campaign["geographic_scope"] for campaign in campaigns},
        key=str.casefold,
    )
    return {
        "topics": [
            (topic, _campaign_topic_label(topic)) for topic in topics
        ],
        "scopes": scopes,
    }


def filter_campaigns(campaigns, topic=None, scope=None, available_campaigns=None):
    topic, scope = validate_campaign_filters(
        topic,
        scope,
        available_campaigns if available_campaigns is not None else campaigns,
    )
    return [
        campaign
        for campaign in campaigns
        if (topic is None or campaign["topic"] == topic)
        and (scope is None or campaign["geographic_scope"] == scope)
    ]


def get_campaign_by_id(campaign_id, include_unpublished=False):
    """Return one campaign by its stable ID, or None when unavailable."""
    ensure_schema()
    if not isinstance(campaign_id, str) or not campaign_id.strip():
        return None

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
                   c.topic, c.event, c.start_date, c.end_date, c.image_url,
                   c.status, c.is_published, c.updated_at, c.updated_by,
                   c.revision, t.task_type,
                   EXISTS(
                       SELECT 1 FROM campaign_publication_history AS h
                       WHERE h.campaign_id = c.id
                   ) AS has_publication_history
            FROM campaigns AS c
            LEFT JOIN campaign_task_types AS t ON t.campaign_id = c.id
            WHERE c.id = ?
            {"AND c.is_published = 1" if not include_unpublished else ""}
            ORDER BY t.position
            """,
            (campaign_id,),
        ).fetchall()

    if not rows:
        return None

    row = rows[0]
    campaign_status = row["status"]
    if campaign_status not in VALID_CAMPAIGN_STATUSES:
        campaign_status = campaign_lifecycle.derive_campaign_state(
            is_published=bool(row["is_published"]),
            has_publication_history=bool(row["has_publication_history"]),
        )
    campaign = {
        "id": row["id"],
        "name": row["name"],
        "description": row["description"],
        "country": row["country"],
        "geographic_scope": row["geographic_scope"],
        "topic": row["topic"],
        "event": row["event"],
        "start_date": row["start_date"],
        "end_date": row["end_date"],
        "image_url": row["image_url"],
        "status": campaign_status,
        "task_types": [
            item["task_type"]
            for item in rows
            if item["task_type"] is not None
        ],
    }
    if include_unpublished:
        campaign["is_published"] = bool(row["is_published"])
        campaign["updated_at"] = row["updated_at"]
        campaign["updated_by"] = row["updated_by"]
        campaign["revision"] = row["revision"]

    validate_campaign_records([campaign])
    return campaign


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


def get_campaign_task_counts(campaign):
    """Return available, completed, and unresolved task counts for a campaign.

    Available = total tasks in the campaign cache (completed + unresolved)
    Completed = tasks with resolved_at not null
    Unresolved = tasks with resolved_at null (open tasks)

    Returns a dict with keys: available, completed, unresolved.
    If the campaign country cannot be resolved, returns zeros.
    """
    resolved = resolve_country(campaign["country"])
    if not resolved:
        return {"available": 0, "completed": 0, "unresolved": 0}

    total_available = 0
    total_completed = 0
    total_unresolved = 0

    for task_type in campaign["task_types"]:
        combo_key = make_search_key(resolved["name"], campaign["topic"], task_type)
        counts = count_combo_tasks_detailed(combo_key)
        total_available += counts["available"]
        total_completed += counts["completed"]
        total_unresolved += counts["unresolved"]

    return {
        "available": total_available,
        "completed": total_completed,
        "unresolved": total_unresolved,
    }


def preview_campaign_tasks(configuration, limit=MAX_CAMPAIGN_TASK_PREVIEW):
    """Return a small, read-only sample using the shared task search engine."""
    changes = validate_campaign_update(configuration)
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise ValueError("Preview limit must be a positive integer.")
    preview_limit = min(limit, MAX_CAMPAIGN_TASK_PREVIEW)
    resolved = resolve_country(changes["country"])
    if not resolved:
        raise ValueError("Campaign country could not be resolved.")

    tasks = []
    seen = set()
    try:
        for task_type in changes["task_types"]:
            remaining = preview_limit - len(tasks)
            if remaining <= 0:
                break
            batch = search_tasks(
                resolved,
                changes["topic"],
                task_type,
                min(remaining, QUERY_LIMIT),
            )
            for task in batch:
                key = (task["qid"], task["taskType"])
                if key not in seen:
                    seen.add(key)
                    tasks.append(task)
                    if len(tasks) == preview_limit:
                        break
    except FetchError:
        logger.exception("Wikidata task preview failed")
        return {
            "status": "error",
            "message": (
                "Wikidata is temporarily unavailable. Please try the task "
                "preview again."
            ),
            "tasks": [],
        }

    if not tasks:
        return {
            "status": "empty",
            "message": (
                "No open tasks currently match this campaign configuration. "
                "Try again later or adjust the campaign filters."
            ),
            "tasks": [],
        }
    return {
        "status": "ready",
        "message": f"Showing {len(tasks)} matching task examples.",
        "tasks": tasks,
    }


def get_campaign_activity_window():
    """Return the 90-day UTC window used for personal campaign activity."""
    today = datetime.now(timezone.utc).date()
    period_start = today - timedelta(days=CAMPAIGN_ACTIVITY_WINDOW_DAYS - 1)
    period_end_exclusive = today + timedelta(days=1)
    return {
        "window_days": CAMPAIGN_ACTIVITY_WINDOW_DAYS,
        "period_start": period_start.isoformat(),
        "period_end": today.isoformat(),
        "query_start": f"{period_start.isoformat()}T00:00:00+00:00",
        "query_end": f"{period_end_exclusive.isoformat()}T00:00:00+00:00",
    }


def _list_editor_campaign_activity_candidates(
    username,
    period_start,
    period_end_exclusive,
    limit,
):
    """Read a bounded set of recent editor visits and cached task metadata."""
    if limit < 1:
        raise ValueError("Activity candidate limit must be positive.")

    ensure_schema()
    with closing(get_connection()) as conn:
        visit_rows = conn.execute(
            """
            SELECT qid, first_seen
            FROM scout_visits
            WHERE username = ?
              AND first_seen >= ?
              AND first_seen < ?
            ORDER BY first_seen DESC, qid
            LIMIT ?
            """,
            (username, period_start, period_end_exclusive, limit + 1),
        ).fetchall()

        truncated = len(visit_rows) > limit
        visits = visit_rows[:limit]
        qids = [row["qid"] for row in visits]
        task_rows = []
        if qids:
            placeholders = ",".join("?" for _ in qids)
            task_rows = conn.execute(
                f"""
                SELECT DISTINCT qid, country, topic, task_type
                FROM tasks
                WHERE qid IN ({placeholders})
                """,
                qids,
            ).fetchall()

    return {
        "visits": {row["qid"]: row["first_seen"] for row in visits},
        "tasks": [dict(row) for row in task_rows],
        "truncated": truncated,
    }


def get_editor_campaign_activity(username, campaigns):
    """Count an editor's recent campaign task opens and matched completions."""
    window = get_campaign_activity_window()
    candidates = _list_editor_campaign_activity_candidates(
        username,
        window["query_start"],
        window["query_end"],
        CAMPAIGN_ACTIVITY_VISIT_LIMIT,
    )

    campaign_ids_by_task = {}
    qids_by_campaign = {}
    for campaign in campaigns:
        qids_by_campaign[campaign["id"]] = set()
        resolved = resolve_country(campaign["country"])
        if not resolved:
            continue
        country_key = (
            "*" if resolved["qid"] == "ALL" else resolved["name"].casefold()
        )
        for task_type in campaign["task_types"]:
            key = (
                country_key,
                campaign["topic"].casefold(),
                task_type,
            )
            campaign_ids_by_task.setdefault(key, set()).add(campaign["id"])

    campaigns_by_qid = {}
    for task in candidates["tasks"]:
        topic = (task.get("topic") or "").casefold()
        task_type = task.get("task_type")
        country = (task.get("country") or "").casefold()
        keys = [(country, topic, task_type), ("*", topic, task_type)]
        for key in keys:
            for campaign_id in campaign_ids_by_task.get(key, ()):
                qids_by_campaign[campaign_id].add(task["qid"])
                campaigns_by_qid.setdefault(task["qid"], set()).add(campaign_id)

    completed_qids = set()
    if candidates["visits"] and campaigns_by_qid:
        edits = fetch_contributions(
            username,
            visits=candidates["visits"],
            display_limit=CAMPAIGN_ACTIVITY_CONTRIBUTION_LIMIT,
        )
        completed_qids = {
            edit["title"]
            for edit in edits
            if edit["title"] in campaigns_by_qid
        }

    return {
        "window_days": window["window_days"],
        "period_start": window["period_start"],
        "period_end": window["period_end"],
        "campaigns": {
            campaign_id: {
                "available": True,
                "opened_tasks": len(qids),
                "completed_tasks": len(qids & completed_qids),
                "truncated": candidates["truncated"],
            }
            for campaign_id, qids in qids_by_campaign.items()
        },
    }


def get_campaign_country_label(value):
    resolved = resolve_country(value)
    if resolved:
        return resolved["name"]
    if isinstance(value, str) and value.strip():
        return value.strip()
    return ""


def validate_campaign_update(values):
    cleaned = {}
    for field, max_length in CAMPAIGN_TEXT_FIELD_LIMITS.items():
        label = field.replace('_', ' ').capitalize()
        value = values.get(field)
        if not isinstance(value, str) or not value.strip():
            raise CampaignFieldError(field, f"{label} is required.")
        value = value.strip()
        if len(value) > max_length:
            raise CampaignFieldError(
                field, f"{label} must be {max_length} characters or fewer."
            )
        cleaned[field] = value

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
    cleaned["start_date"], cleaned["end_date"] = normalize_campaign_dates(
        values.get("start_date"),
        values.get("end_date"),
    )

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
                    start_date, end_date, image_url, status, is_published,
                    position, updated_at, updated_by, revision
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'draft', 0, ?, ?, ?, 1)
                """,
                (
                    campaign_id,
                    changes["name"],
                    changes["description"],
                    changes["country"],
                    changes["geographic_scope"],
                    changes["topic"],
                    changes.get("start_date"),
                    changes.get("end_date"),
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
                    topic = ?, start_date = ?, end_date = ?, image_url = ?,
                    updated_at = ?, updated_by = ?, revision = ?
                WHERE id = ? AND revision = ?
                """,
                (
                    changes["name"], changes["description"], changes["country"],
                    changes["geographic_scope"], changes["topic"],
                    changes.get("start_date"), changes.get("end_date"),
                    changes.get("image_url"),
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
