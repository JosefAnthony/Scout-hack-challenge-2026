import json
import logging
import os
import sqlite3
from datetime import datetime, timezone

from database.db import ensure_schema, get_connection
from services.task_types import get_hint

logger = logging.getLogger(__name__)

VALID_DIFFICULTIES = {"beginner", "intermediate", "general"}
SEARCH_TTL_SECONDS = int(os.environ.get("SCOUT_SEARCH_TTL", str(6 * 60 * 60)))


def _now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ================= SAVE TASKS =================
def save_tasks(tasks, fetched_at=None):

    fetched_at = fetched_at or _now_iso()

    ensure_schema()

    conn = get_connection()
    cursor = conn.cursor()

    saved = 0

    for task in tasks:

        cursor.execute("""
        INSERT INTO tasks (
            qid,
            label,
            country,
            topic,
            task_type,
            message,
            action,
            property,
            difficulty,
            wikidata_url,
            fetched_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(qid, task_type) DO UPDATE SET
            label = excluded.label,
            country = excluded.country,
            topic = excluded.topic,
            message = excluded.message,
            action = excluded.action,
            property = excluded.property,
            difficulty = excluded.difficulty,
            wikidata_url = excluded.wikidata_url,
            fetched_at = excluded.fetched_at
        """, (
            task["qid"],
            task["label"],
            task["country"],
            task["topic"],
            task["taskType"],
            task["message"],
            task["action"],
            task["property"],
            task["difficulty"],
            task["wikidataUrl"],
            fetched_at
        ))

        saved += cursor.rowcount

    conn.commit()
    conn.close()

    return saved


# ================= GET CACHED TASKS =================
def get_cached_tasks(country, topic, task_type, difficulty=None, limit=20, offset=0):

    ensure_schema()

    query = """
    SELECT
        qid,
        label,
        country,
        topic,
        task_type,
        message,
        action,
        property,
        difficulty,
        wikidata_url,
        fetched_at
    FROM tasks
    WHERE country = ?
    AND topic = ?
    AND task_type = ?
    """

    params = [country, topic, task_type]

    if difficulty:
        query += " AND difficulty = ?"
        params.append(difficulty)

    query += " ORDER BY label COLLATE NOCASE LIMIT ? OFFSET ?"
    params.extend([limit, offset])

    conn = get_connection()
    rows = conn.execute(query, params).fetchall()
    conn.close()

    return [_row_to_task(row) for row in rows]


# ================= COUNT CACHED TASKS =================
def count_cached_tasks(country, topic, task_type, difficulty=None):

    ensure_schema()

    query = """
    SELECT COUNT(*) FROM tasks
    WHERE country = ?
    AND topic = ?
    AND task_type = ?
    """
    params = [country, topic, task_type]

    if difficulty:
        query += " AND difficulty = ?"
        params.append(difficulty)

    conn = get_connection()
    count = conn.execute(query, params).fetchone()[0]
    conn.close()

    return count


# ================= REPLACE A COMBO'S CACHE (refresh only) =================
def replace_combo_tasks(tasks, country, topic, task_type, fetched_at=None):

    fetched_at = fetched_at or _now_iso()

    ensure_schema()

    conn = get_connection()
    cursor = conn.cursor()

    cursor.execute(
        "DELETE FROM tasks WHERE country = ? AND topic = ? AND task_type = ?",
        (country, topic, task_type)
    )

    for task in tasks:

        cursor.execute("""
        INSERT OR IGNORE INTO tasks (
            qid, label, country, topic, task_type, message, action,
            property, difficulty, wikidata_url, fetched_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            task["qid"],
            task["label"],
            task["country"],
            task["topic"],
            task["taskType"],
            task["message"],
            task["action"],
            task["property"],
            task["difficulty"],
            task["wikidataUrl"],
            fetched_at
        ))

    conn.commit()
    conn.close()


# ================= COMBOS CURRENTLY IN CACHE =================
def get_cached_combos():

    ensure_schema()

    conn = get_connection()
    rows = conn.execute(
        "SELECT DISTINCT country, topic, task_type FROM tasks ORDER BY 1, 2, 3"
    ).fetchall()
    conn.close()

    return [(row["country"], row["topic"], row["task_type"]) for row in rows]


# ================= FULL SEARCH RESULT CACHE =================
def make_search_key(country, topic, task_type, difficulty=None):
    """Build a stable key from the resolved filters used by the API."""
    return "|".join(
        str(value or "") for value in (country, topic, task_type, difficulty)
    )


def get_cached_search(search_key, max_age_seconds=None):
    """Return a stored search payload, or None if it is missing or stale.

    ``max_age_seconds=None`` keeps the entry regardless of age; callers pass
    the TTL explicitly so it can be configured without editing this helper.
    """
    ttl = max_age_seconds

    ensure_schema()

    conn = get_connection()
    row = conn.execute(
        "SELECT payload, fetched_at FROM task_searches WHERE search_key = ?",
        (search_key,),
    ).fetchone()
    conn.close()

    if not row:
        return None

    if ttl is not None:
        try:
            fetched_at = datetime.fromisoformat(
                str(row["fetched_at"]).replace("Z", "+00:00")
            )
            age = (datetime.now(timezone.utc) - fetched_at).total_seconds()
            if age > ttl:
                return None
        except (TypeError, ValueError):
            return None

    try:
        return json.loads(row["payload"])
    except (TypeError, ValueError):
        return None


def save_search(search_key, payload, fetched_at=None):
    """Store a complete search result for fast subsequent requests."""
    fetched_at = fetched_at or _now_iso()

    ensure_schema()

    conn = get_connection()
    conn.execute("""
    INSERT INTO task_searches (search_key, payload, fetched_at)
    VALUES (?, ?, ?)
    ON CONFLICT(search_key) DO UPDATE SET
        payload = excluded.payload,
        fetched_at = excluded.fetched_at
    """, (search_key, json.dumps(payload), fetched_at))
    conn.commit()
    conn.close()


def _row_to_task(row):
    return {
        "qid": row["qid"],
        "label": row["label"],
        "country": row["country"],
        "topic": row["topic"],
        "taskType": row["task_type"],
        "message": row["message"],
        "action": row["action"],
        "property": row["property"],
        "wikidataUrl": row["wikidata_url"],
        "difficulty": row["difficulty"],
        "hint": get_hint(row["task_type"]),
        "fetchedAt": row["fetched_at"],
    }
