import logging
import sqlite3
from datetime import datetime, timezone

from database.db import ensure_schema, get_connection
from services.task_types import get_hint

logger = logging.getLogger(__name__)

VALID_DIFFICULTIES = {"beginner", "intermediate", "general"}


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
