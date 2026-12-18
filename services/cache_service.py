import json
import logging
import os
import sqlite3
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone

from database.db import (
    assert_database_integrity,
    check_database_integrity,
    ensure_schema,
    get_connection,
)
from services.property_catalog import POOL_LANGUAGE, gap_language
from services.task_types import get_hint, get_language

logger = logging.getLogger(__name__)

VALID_DIFFICULTIES = {"beginner", "intermediate", "general"}
MAX_CACHE_PAGE_SIZE = 60
VALID_TASK_SORTS = {"title", "difficulty", "freshness"}
SEARCH_TTL_SECONDS = int(os.environ.get("SCOUT_SEARCH_TTL", str(15 * 60)))

# Deterministic ORDER BY clauses for the finder's sort options. Every clause
# ends with the QID and task id so rows with equal metadata stay in a stable
# order; missing metadata sorts last.
SORT_ORDERS = {
    "title": """
    ORDER BY (t.label IS NULL OR TRIM(t.label) = '') ASC,
             LOWER(TRIM(COALESCE(t.label, ''))) ASC,
             LOWER(COALESCE(t.qid, '')) ASC,
             ct.task_id DESC
    """,
    "difficulty": """
    ORDER BY CASE LOWER(TRIM(COALESCE(t.difficulty, '')))
                 WHEN 'beginner' THEN 0
                 WHEN 'intermediate' THEN 1
                 WHEN 'general' THEN 2
                 ELSE 3
             END ASC,
             (t.difficulty IS NULL OR TRIM(t.difficulty) = '') ASC,
             LOWER(TRIM(COALESCE(t.difficulty, ''))) ASC,
             LOWER(COALESCE(t.qid, '')) ASC,
             ct.task_id DESC
    """,
    "freshness": """
    ORDER BY (julianday(t.fetched_at) IS NULL) ASC,
             julianday(t.fetched_at) DESC,
             LOWER(COALESCE(t.qid, '')) ASC,
             ct.task_id DESC
    """,
}

# A fresh filter selection must not wait behind leftovers from an earlier broad
# "all" request. Direct requests are highest; their expansion/deferrals remain
# above the legacy sweep backlog.
USER_REQUEST_PRIORITY = 2
FOLLOWUP_REQUEST_PRIORITY = 1
BACKGROUND_REQUEST_PRIORITY = 0


def _now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _task_language(task):
    """Return explicit task language metadata, else the catalog language."""
    language = task.get("language")
    if isinstance(language, str) and language.strip():
        return language.strip()
    return get_language(task.get("taskType") or "")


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
            language,
            fetched_at,
            discovered_at,
            resolved_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)
        ON CONFLICT(qid, task_type) DO UPDATE SET
            label = excluded.label,
            country = excluded.country,
            topic = excluded.topic,
            message = excluded.message,
            action = excluded.action,
            property = excluded.property,
            difficulty = excluded.difficulty,
            wikidata_url = excluded.wikidata_url,
            language = excluded.language,
            fetched_at = excluded.fetched_at,
            resolved_at = NULL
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
            _task_language(task),
            fetched_at,
            fetched_at
        ))

        saved += cursor.rowcount

    conn.commit()
    conn.close()

    return saved


# ================= GET CACHED TASKS =================
def get_cached_tasks(country, topic, task_type, difficulty=None, limit=20, offset=0):
    limit = max(1, min(int(limit), MAX_CACHE_PAGE_SIZE))
    offset = max(0, int(offset))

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
        language,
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
            property, difficulty, wikidata_url, language, fetched_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
            _task_language(task),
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
    """Build a stable key from the resolved filters used by the API.

    ``task_type`` can be a single value or comma-separated list of task types.
    """
    return "|".join(
        str(value or "") for value in (country, topic, task_type, difficulty)
    )


def make_direct_search_key(
    country,
    topic,
    task_type,
    difficulty=None,
    limit=20,
    language=None,
):
    """Build a direct-result cache key without colliding with pool keys."""
    filters = make_search_key(country, topic, task_type, difficulty)
    return f"direct|{filters}|limit={int(limit)}|lang={language or ''}"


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


# ================= GROWING TASK POOL =================
def get_task_ids(tasks):
    """Resolve task dicts to their canonical pool row ids."""
    ensure_schema()
    conn = get_connection()
    ids = []
    for task in tasks:
        row = conn.execute(
            "SELECT id FROM tasks WHERE qid = ? AND task_type = ?",
            (task["qid"], task.get("taskType")),
        ).fetchone()
        if row:
            ids.append(row["id"])
    conn.close()
    return ids


def link_combo_tasks(combo_key, task_ids, discovered_at=None):
    """Make canonical tasks reachable from a filter combo."""
    if not task_ids:
        return
    discovered_at = discovered_at or _now_iso()

    ensure_schema()
    conn = get_connection()
    conn.executemany("""
    INSERT OR IGNORE INTO combo_tasks (combo_key, task_id, discovered_at)
    VALUES (?, ?, ?)
    """, [(combo_key, task_id, discovered_at) for task_id in task_ids])
    conn.commit()
    conn.close()

def get_pool_page(combo_key, cursor=None, limit=20):
    """Keyset page from the pool, newest discoveries first (no SQL OFFSET)."""
    limit = max(1, min(int(limit), MAX_CACHE_PAGE_SIZE))   
 """Keyset page from the pool, newest discoveries first (no SQL OFFSET)."""

def get_pool_page(combo_key, cursor=None, limit=20, difficulty=None):
    """Keyset page from the pool, newest discoveries first (no SQL OFFSET)."""
    limit = max(1, min(int(limit), MAX_CACHE_PAGE_SIZE))
    ensure_schema()

    params = [combo_key]
    cursor_clause = ""
    if cursor is not None:
        cursor_clause = "AND ct.task_id < ?"
        params.append(int(cursor))
    difficulty_clause = ""
    if difficulty:
        difficulty_clause = "AND t.difficulty = ?"
        params.append(difficulty)
    params.append(limit)

    conn = get_connection()
    rows = conn.execute(f"""
    SELECT t.qid, t.label, t.country, t.topic, t.task_type, t.message,
           t.action, t.property, t.difficulty, t.wikidata_url, t.language,
           t.fetched_at, ct.task_id, ct.discovered_at
    FROM combo_tasks ct
    JOIN tasks t ON t.id = ct.task_id
    WHERE ct.combo_key = ?
      AND t.resolved_at IS NULL
      {cursor_clause}
      {difficulty_clause}
    ORDER BY ct.task_id DESC
    LIMIT ?
    """, params).fetchall()
    conn.close()

    tasks = []
    for row in rows:
        task = _row_to_task(row)
        task["id"] = row["task_id"]
        task["discoveredAt"] = row["discovered_at"]
        tasks.append(task)
    return tasks


def get_sorted_pool_page(
    combo_key,
    offset=0,
    limit=20,
    difficulty=None,
    sort="title",
):
    """Offset page from the pool ordered by a finder sort option.

    Sorting happens in SQL before the page is sliced, so the order stays
    consistent across pages. Missing metadata sorts last and the QID/task id
    tie-breaks keep results deterministic.
    """
    limit = max(1, min(int(limit), MAX_CACHE_PAGE_SIZE))
    offset = max(0, int(offset))
    ensure_schema()

    order = SORT_ORDERS.get(sort)
    if order is None:
        raise ValueError(f"Unknown sort: {sort!r}")

    params = [combo_key]
    difficulty_clause = ""
    if difficulty:
        difficulty_clause = "AND t.difficulty = ?"
        params.append(difficulty)
    params.extend([limit, int(offset)])

    conn = get_connection()
    rows = conn.execute(f"""
    SELECT t.qid, t.label, t.country, t.topic, t.task_type, t.message,
           t.action, t.property, t.difficulty, t.wikidata_url, t.language,
           t.fetched_at, ct.task_id, ct.discovered_at
    FROM combo_tasks ct
    JOIN tasks t ON t.id = ct.task_id
    WHERE ct.combo_key = ?
      AND t.resolved_at IS NULL
      {difficulty_clause}
    {order}
    LIMIT ? OFFSET ?
    """, params).fetchall()
    conn.close()

    tasks = []
    for row in rows:
        task = _row_to_task(row)
        task["id"] = row["task_id"]
        task["discoveredAt"] = row["discovered_at"]
        tasks.append(task)
    return tasks


def count_pool_tasks(combo_key, difficulty=None):
    ensure_schema()
    difficulty_clause = ""
    params = [combo_key]
    if difficulty:
        difficulty_clause = "AND t.difficulty = ?"
        params.append(difficulty)
    conn = get_connection()
    count = conn.execute(f"""
    SELECT COUNT(*) FROM combo_tasks ct
    JOIN tasks t ON t.id = ct.task_id
    WHERE ct.combo_key = ? AND t.resolved_at IS NULL
      {difficulty_clause}
    """, params).fetchone()[0]
    conn.close()
    return count


def count_combo_tasks_detailed(combo_key, difficulty=None):
    """Return available, completed, and unresolved counts for a combo.

    Available = total tasks in the combo (completed + unresolved)
    Completed = tasks with resolved_at not null
    Unresolved = tasks with resolved_at null (open tasks)
    """
    ensure_schema()
    difficulty_clause = ""
    params = [combo_key]
    if difficulty:
        difficulty_clause = "AND t.difficulty = ?"
        params.append(difficulty)
    conn = get_connection()
    row = conn.execute(f"""
    SELECT
        COUNT(*) AS total,
        SUM(CASE WHEN t.resolved_at IS NOT NULL THEN 1 ELSE 0 END) AS completed,
        SUM(CASE WHEN t.resolved_at IS NULL THEN 1 ELSE 0 END) AS unresolved
    FROM combo_tasks ct
    JOIN tasks t ON t.id = ct.task_id
    WHERE ct.combo_key = ?
      {difficulty_clause}
    """, params).fetchone()
    conn.close()
    if row:
        return {
            "available": row["total"],
            "completed": row["completed"] or 0,
            "unresolved": row["unresolved"] or 0,
        }
    return {"available": 0, "completed": 0, "unresolved": 0}


def mark_resolved(keys):
    """Mark (qid, task_type) pairs as fixed so they leave every combo pool."""
    if not keys:
        return 0

    ensure_schema()
    conn = get_connection()
    resolved_at = _now_iso()
    conn.executemany(
        "UPDATE tasks SET resolved_at = ? WHERE qid = ? AND task_type = ?",
        [(resolved_at, qid, task_type) for qid, task_type in keys],
    )
    changed = conn.total_changes
    conn.commit()
    conn.close()
    return changed


# ================= DISCOVERY STATE =================
def ensure_combo_state(combo_key, country, topic, task_type):
    ensure_schema()
    conn = get_connection()
    conn.execute("""
    INSERT OR IGNORE INTO combo_state (combo_key, country, topic, task_type)
    VALUES (?, ?, ?, ?)
    """, (combo_key, country, topic, task_type))
    conn.commit()
    conn.close()


def get_combo_state(combo_key):
    ensure_schema()
    conn = get_connection()
    row = conn.execute(
        "SELECT * FROM combo_state WHERE combo_key = ?", (combo_key,)
    ).fetchone()
    conn.close()
    return dict(row) if row else None


def set_combo_cursor(combo_key, cursor, success=True, fetched_at=None):
    ensure_schema()
    conn = get_connection()
    if success:
        conn.execute("""
        UPDATE combo_state
        SET cursor = ?, last_refresh = ?, fail_count = 0
        WHERE combo_key = ?
        """, (cursor, fetched_at or _now_iso(), combo_key))
    else:
        conn.execute("""
        UPDATE combo_state SET fail_count = fail_count + 1 WHERE combo_key = ?
        """, (combo_key,))
    conn.commit()
    conn.close()


def get_due_combo_keys(max_age_seconds):
    ensure_schema()
    cutoff = (
        datetime.now(timezone.utc) - timedelta(seconds=max_age_seconds)
    ).isoformat(timespec="seconds")
    conn = get_connection()
    rows = conn.execute("""
    SELECT combo_key FROM combo_state
    WHERE last_refresh IS NULL OR last_refresh < ?
    ORDER BY last_refresh ASC
    """, (cutoff,)).fetchall()
    conn.close()
    return [row["combo_key"] for row in rows]


# ================= FAIR SAMPLING ROTATION =================
def get_sampling_offset(scope_key):
    ensure_schema()
    conn = get_connection()
    row = conn.execute(
        "SELECT next_offset FROM discovery_sampling WHERE scope_key = ?",
        (scope_key,),
    ).fetchone()
    conn.close()
    return int(row["next_offset"]) if row else 0


def set_sampling_offset(scope_key, next_offset, updated_at=None):
    ensure_schema()
    conn = get_connection()
    conn.execute("""
    INSERT INTO discovery_sampling (scope_key, next_offset, updated_at)
    VALUES (?, ?, ?)
    ON CONFLICT(scope_key) DO UPDATE SET
        next_offset = excluded.next_offset,
        updated_at = excluded.updated_at
    """, (scope_key, int(next_offset), updated_at or _now_iso()))
    conn.commit()
    conn.close()


# ================= SEEN ITEMS =================
def record_seen(combo_key, qids):
    if not qids:
        return
    ensure_schema()
    conn = get_connection()
    seen_at = _now_iso()
    conn.executemany("""
    INSERT OR IGNORE INTO seen_tasks (combo_key, qid, first_seen)
    VALUES (?, ?, ?)
    """, [(combo_key, qid, seen_at) for qid in qids])
    conn.commit()
    conn.close()


def filter_unseen(combo_key, tasks):
    ensure_schema()
    conn = get_connection()
    seen = {
        row["qid"] for row in conn.execute(
            "SELECT qid FROM seen_tasks WHERE combo_key = ?", (combo_key,)
        ).fetchall()
    }
    conn.close()
    return [task for task in tasks if task["qid"] not in seen]


# ================= ASYNC REFRESH REQUESTS =================
def queue_refresh(combo_key, priority=USER_REQUEST_PRIORITY):
    """Queue a user-driven refresh at the front of the worker's queue."""
    ensure_schema()
    conn = get_connection()
    conn.execute("""
    INSERT INTO refresh_requests (combo_key, requested_at, priority)
    VALUES (?, ?, ?)
    ON CONFLICT(combo_key) DO UPDATE SET
        requested_at = excluded.requested_at,
        priority = MAX(COALESCE(refresh_requests.priority, 0), excluded.priority)
    """, (combo_key, _now_iso(), priority))
    conn.commit()
    conn.close()


def pop_refresh_request_items(limit=10):
    """Take due requests, highest priority first; retries are future-dated."""
    ensure_schema()
    conn = get_connection()
    rows = conn.execute("""
    SELECT combo_key, priority FROM refresh_requests
    WHERE requested_at <= ?
    ORDER BY priority DESC, requested_at ASC LIMIT ?
    """, (_now_iso(), limit)).fetchall()
    keys = [row["combo_key"] for row in rows]
    if keys:
        conn.executemany(
            "DELETE FROM refresh_requests WHERE combo_key = ?",
            [(key,) for key in keys],
        )
        conn.commit()
    conn.close()
    return [
        {
            "combo_key": row["combo_key"],
            "priority": int(row["priority"] or BACKGROUND_REQUEST_PRIORITY),
        }
        for row in rows
    ]


def pop_refresh_requests(limit=10):
    """Compatibility wrapper returning only the combo keys."""
    return [item["combo_key"] for item in pop_refresh_request_items(limit)]


def retry_refresh(combo_key, delay_seconds=300,
                  priority=FOLLOWUP_REQUEST_PRIORITY):
    """Requeue a failed/deferred combo without creating a tight retry loop."""
    when = (
        datetime.now(timezone.utc) + timedelta(seconds=delay_seconds)
    ).isoformat(timespec="seconds")
    ensure_schema()
    conn = get_connection()
    conn.execute("""
    INSERT INTO refresh_requests (combo_key, requested_at, priority)
    VALUES (?, ?, ?)
    ON CONFLICT(combo_key) DO UPDATE SET
        requested_at = excluded.requested_at,
        priority = MAX(COALESCE(refresh_requests.priority, 0), excluded.priority)
    """, (combo_key, when, priority))
    conn.commit()
    conn.close()


def count_refresh_requests():
    ensure_schema()
    conn = get_connection()
    count = conn.execute("SELECT COUNT(*) FROM refresh_requests").fetchone()[0]
    conn.close()
    return count


# ================= DISCOVERY WORKER METRICS =================
_METRIC_COLUMNS = (
    "id",
    "recorded_at",
    "mode",
    "started_at",
    "finished_at",
    "duration_ms",
    "query_count",
    "query_duration_ms",
    "successes",
    "failures",
    "queued_requests",
    "queued_requests_remaining",
    "tasks_saved",
)


def _metric_number(metrics, field, default, converter):
    raw = metrics.get(field, default)
    if raw is None:
        return converter(default)
    try:
        return converter(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid discovery metric '{field}': {raw!r}") from exc


def record_discovery_metrics(metrics):
    """Persist one allowlisted, structured discovery cycle metric record.

    Extra keys (including any accidental secrets or request payloads) are
    discarded so only known numeric/timestamp fields are stored or logged.
    """
    if not isinstance(metrics, Mapping):
        raise ValueError("Discovery metrics must be a mapping.")

    recorded_at = _now_iso()
    mode = str(metrics.get("mode") or "worker").strip()[:32] or "worker"
    started_at = str(metrics.get("started_at") or recorded_at)
    finished_at = str(metrics.get("finished_at") or recorded_at)
    values = {
        "recorded_at": recorded_at,
        "mode": mode,
        "started_at": started_at,
        "finished_at": finished_at,
        "duration_ms": max(
            0.0,
            _metric_number(metrics, "duration_ms", 0.0, float),
        ),
        "query_count": max(
            0,
            _metric_number(metrics, "query_count", 0, int),
        ),
        "query_duration_ms": max(
            0.0,
            _metric_number(metrics, "query_duration_ms", 0.0, float),
        ),
        "successes": max(
            0,
            _metric_number(metrics, "successes", 0, int),
        ),
        "failures": max(
            0,
            _metric_number(metrics, "failures", 0, int),
        ),
        "queued_requests": max(
            0,
            _metric_number(metrics, "queued_requests", 0, int),
        ),
        "queued_requests_remaining": max(
            0,
            _metric_number(metrics, "queued_requests_remaining", 0, int),
        ),
        "tasks_saved": max(
            0,
            _metric_number(metrics, "tasks_saved", 0, int),
        ),
    }

    ensure_schema()
    conn = get_connection()
    cursor = conn.execute(
        """
        INSERT INTO discovery_metrics (
            recorded_at, mode, started_at, finished_at, duration_ms,
            query_count, query_duration_ms, successes, failures,
            queued_requests, queued_requests_remaining, tasks_saved
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            values["recorded_at"],
            values["mode"],
            values["started_at"],
            values["finished_at"],
            values["duration_ms"],
            values["query_count"],
            values["query_duration_ms"],
            values["successes"],
            values["failures"],
            values["queued_requests"],
            values["queued_requests_remaining"],
            values["tasks_saved"],
        ),
    )
    metric_id = cursor.lastrowid
    conn.commit()
    conn.close()
    return {"id": metric_id, **values}


# Compatibility aliases with explicit worker-cycle names.
record_worker_cycle_metrics = record_discovery_metrics


def get_discovery_metrics(limit=50):
    """Return recent structured discovery cycle metrics, newest first."""
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise ValueError("Metrics limit must be a positive integer.")
    columns = ", ".join(_METRIC_COLUMNS)
    ensure_schema()
    conn = get_connection()
    rows = conn.execute(
        f"""
        SELECT {columns}
        FROM discovery_metrics
        ORDER BY id DESC
        LIMIT ?
        """,
        (limit,),
    ).fetchall()
    conn.close()
    return [dict(row) for row in rows]


get_worker_cycle_metrics = get_discovery_metrics


def check_task_pool_integrity(db_path=None):
    """Read-only integrity and foreign-key check for the task-pool database."""
    return check_database_integrity(db_path)


def assert_task_pool_integrity(db_path=None):
    """Raise DatabaseIntegrityError when task-pool integrity checks fail."""
    return assert_database_integrity(db_path)


def _row_to_task(row):
    language = row["language"]
    if not (isinstance(language, str) and language.strip()):
        language = get_language(row["task_type"])
    task = {
        "qid": row["qid"],
        "label": row["label"],
        "country": row["country"],
        "topic": row["topic"],
        "taskType": row["task_type"],
        "gapLanguage": gap_language(row["task_type"], POOL_LANGUAGE),
        "message": row["message"],
        "action": row["action"],
        "property": row["property"],
        "wikidataUrl": row["wikidata_url"],
        "difficulty": row["difficulty"],
        "hint": get_hint(row["task_type"]),
        "fetchedAt": row["fetched_at"],
    }
    if language:
        task["language"] = (
            language.strip() if isinstance(language, str) else language
        )
    return task


def count_orphaned_tasks():
    """Count task rows that are not referenced by any combo."""
    ensure_schema()
    conn = get_connection()
    try:
        row = conn.execute("""
            SELECT COUNT(*)
            FROM tasks AS t
            WHERE NOT EXISTS (
                SELECT 1
                FROM combo_tasks AS ct
                WHERE ct.task_id = t.id
            )
        """).fetchone()
        return int(row[0])
    finally:
        conn.close()


def delete_orphaned_tasks():
    """Delete unreferenced task rows safely and return the number deleted."""
    ensure_schema()
    conn = get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.execute("""
            DELETE FROM tasks
            WHERE NOT EXISTS (
                SELECT 1
                FROM combo_tasks AS ct
                WHERE ct.task_id = tasks.id
            )
        """)
        deleted = cursor.rowcount
        conn.commit()
        return deleted
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
