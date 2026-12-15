import logging
import os
import sqlite3
from pathlib import Path

logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent.parent
_ensured_paths = set()


def get_db_path():
    return os.environ.get("SCOUT_DB_PATH", str(BASE_DIR / "data" / "tasks.db"))


def get_connection():
    conn = sqlite3.connect(get_db_path(), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def ensure_schema():
    db_path = get_db_path()
    if db_path in _ensured_paths:
        return
    os.makedirs(os.path.dirname(db_path), exist_ok=True)

    conn = sqlite3.connect(db_path, timeout=30)
    cursor = conn.cursor()
    cursor.execute("PRAGMA foreign_keys = ON")

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS tasks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        qid TEXT NOT NULL,
        label TEXT,
        country TEXT,
        topic TEXT,
        task_type TEXT,
        message TEXT,
        action TEXT,
        property TEXT,
        difficulty TEXT,
        wikidata_url TEXT,
        fetched_at TEXT,
        discovered_at TEXT,
        resolved_at TEXT,
        UNIQUE (qid, task_type)
    )
    """)

    # ================= MIGRATION: legacy tables without fetched_at =================
    columns = {row[1] for row in cursor.execute("PRAGMA table_info(tasks)")}

    if "fetched_at" not in columns:
        logger.info("Migrating tasks table: adding fetched_at column")
        cursor.execute("ALTER TABLE tasks ADD COLUMN fetched_at TEXT")

    for column in ("discovered_at", "resolved_at"):
        if column not in columns:
            logger.info("Migrating tasks table: adding %s column", column)
            cursor.execute(f"ALTER TABLE tasks ADD COLUMN {column} TEXT")

    # ================= MIGRATION: missing UNIQUE(qid, task_type) =================
    # Older databases were created without the table-level UNIQUE constraint.
    # save_tasks() uses ON CONFLICT(qid, task_type), which fails unless a unique
    # index covering exactly those two columns exists.
    has_unique_qid_type = False
    for idx in cursor.execute("PRAGMA index_list(tasks)").fetchall():
        if not idx[2]:  # idx[2] is the "unique" flag
            continue
        index_columns = tuple(
            info[2]
            for info in cursor.execute(f'PRAGMA index_info("{idx[1]}")')
            if info[2] is not None
        )
        if len(index_columns) == 2 and set(index_columns) == {"qid", "task_type"}:
            has_unique_qid_type = True
            break

    if not has_unique_qid_type:
        logger.info("Migrating tasks table: deduplicating and adding UNIQUE(qid, task_type)")
        cursor.execute("""
        DELETE FROM tasks
        WHERE qid IS NOT NULL
          AND task_type IS NOT NULL
          AND id NOT IN (
              SELECT MAX(id) FROM tasks
              WHERE qid IS NOT NULL AND task_type IS NOT NULL
              GROUP BY qid, task_type
          )
        """)
        cursor.execute("""
        CREATE UNIQUE INDEX idx_tasks_qid_type ON tasks (qid, task_type)
        """)

    # ================= COUNTRIES CACHE =================
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS countries (
        qid TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        iso2 TEXT
    )
    """)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS country_regions (
        country_qid TEXT NOT NULL REFERENCES countries(qid) ON DELETE CASCADE,
        region_qid TEXT NOT NULL,
        PRIMARY KEY (country_qid, region_qid)
    )
    """)
    cursor.execute("""
    CREATE INDEX IF NOT EXISTS idx_country_regions_region
    ON country_regions (region_qid, country_qid)
    """)

    # ================= CAMPAIGNS =================
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS campaigns (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        description TEXT NOT NULL,
        country TEXT NOT NULL,
        geographic_scope TEXT NOT NULL,
        topic TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'published',
        is_published INTEGER NOT NULL DEFAULT 1,
        position INTEGER NOT NULL,
        updated_at TEXT,
        updated_by TEXT,
        revision INTEGER NOT NULL DEFAULT 1
    )
    """)
    campaign_columns = {
        row[1] for row in cursor.execute("PRAGMA table_info(campaigns)")
    }
    if "status" not in campaign_columns:
        logger.info("Migrating campaigns table: adding status column")
        cursor.execute(
            "ALTER TABLE campaigns ADD COLUMN status TEXT NOT NULL DEFAULT 'published'"
        )
    if "is_published" not in campaign_columns:
        logger.info("Migrating campaigns table: adding is_published column")
        cursor.execute(
            "ALTER TABLE campaigns ADD COLUMN is_published INTEGER NOT NULL DEFAULT 1"
        )
    for column, definition in (
        ("image_url", "TEXT"),
        ("updated_at", "TEXT"),
        ("updated_by", "TEXT"),
        ("revision", "INTEGER NOT NULL DEFAULT 1"),
    ):
        if column not in campaign_columns:
            logger.info("Migrating campaigns table: adding %s column", column)
            cursor.execute(f"ALTER TABLE campaigns ADD COLUMN {column} {definition}")
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS campaign_task_types (
        campaign_id TEXT NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
        task_type TEXT NOT NULL,
        position INTEGER NOT NULL,
        PRIMARY KEY (campaign_id, task_type),
        UNIQUE (campaign_id, position)
    )
    """)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS campaign_publication_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        campaign_id TEXT NOT NULL REFERENCES campaigns(id),
        action TEXT NOT NULL CHECK (action IN ('published', 'unpublished')),
        actor_username TEXT NOT NULL,
        changed_at TEXT NOT NULL
    )
    """)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS campaign_analytics_daily (
        campaign_id TEXT NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
        metric TEXT NOT NULL CHECK (metric IN ('campaign_view', 'task_open')),
        metric_date TEXT NOT NULL,
        event_count INTEGER NOT NULL DEFAULT 0 CHECK (event_count >= 0),
        PRIMARY KEY (campaign_id, metric, metric_date)
    )
    """)

    # ================= BROAD SEARCH RESULTS =================
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS task_searches (
        search_key TEXT PRIMARY KEY,
        payload TEXT NOT NULL,
        fetched_at TEXT NOT NULL
    )
    """)

    # ================= SCOUT TASK VISITS =================
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS scout_visits (
        username TEXT NOT NULL,
        qid TEXT NOT NULL,
        first_seen TEXT NOT NULL,
        PRIMARY KEY (username, qid)
    )
    """)

    # ================= USER PREFERENCES =================
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS user_preferences (
        username TEXT PRIMARY KEY,
        locale TEXT NOT NULL,
        task_density TEXT NOT NULL
    )
    """)

    # ================= DISCOVERY STATE =================
    # One row per concrete (country, topic, task type) query. The cursor is the
    # WDQS OFFSET used by the background job only; interactive pages never see it.
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS combo_state (
        combo_key TEXT PRIMARY KEY,
        country TEXT NOT NULL,
        topic TEXT NOT NULL,
        task_type TEXT NOT NULL,
        cursor INTEGER NOT NULL DEFAULT 0,
        last_refresh TEXT,
        fail_count INTEGER NOT NULL DEFAULT 0
    )
    """)

    # Items already surfaced for a combo. Used to avoid rediscovering the same
    # Wikidata items on every refresh cycle.
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS seen_tasks (
        combo_key TEXT NOT NULL,
        qid TEXT NOT NULL,
        first_seen TEXT NOT NULL,
        PRIMARY KEY (combo_key, qid)
    )
    """)

    # Combos explicitly requested by the "Refresh from Wikidata" button or an
    # empty filter page. New user requests outrank leftovers from broad
    # expansions so a fresh selection is never stuck behind a long backlog.
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS refresh_requests (
        combo_key TEXT PRIMARY KEY,
        requested_at TEXT NOT NULL,
        priority INTEGER NOT NULL DEFAULT 0
    )
    """)

    refresh_columns = {
        row[1] for row in cursor.execute("PRAGMA table_info(refresh_requests)")
    }
    if "priority" not in refresh_columns:
        logger.info("Migrating refresh_requests table: adding priority column")
        cursor.execute(
            "ALTER TABLE refresh_requests ADD COLUMN priority INTEGER NOT NULL DEFAULT 0"
        )

    # Links a pooled task to every filter combo that should surface it. This
    # keeps one canonical task row per (qid, task_type) while allowing a result
    # to appear under narrow and broad filters at the same time.
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS combo_tasks (
        combo_key TEXT NOT NULL,
        task_id INTEGER NOT NULL,
        discovered_at TEXT NOT NULL,
        PRIMARY KEY (combo_key, task_id)
    )
    """)

    # ================= INDEXES =================
    cursor.execute("""
    CREATE INDEX IF NOT EXISTS idx_tasks_combo
    ON tasks (country, topic, task_type)
    """)
    cursor.execute("""
    CREATE INDEX IF NOT EXISTS idx_combo_tasks_page
    ON combo_tasks (combo_key, task_id)
    """)
    cursor.execute("""
    CREATE INDEX IF NOT EXISTS idx_campaign_analytics_retention
    ON campaign_analytics_daily (metric_date)
    """)
    cursor.execute("""
    CREATE INDEX IF NOT EXISTS idx_combo_state_due
    ON combo_state (last_refresh)
    """)
    cursor.execute("""
    CREATE INDEX IF NOT EXISTS idx_refresh_requests_priority
    ON refresh_requests (priority, requested_at)
    """)

    conn.commit()
    conn.close()
    _ensured_paths.add(db_path)
    logger.info("Database schema ensured at %s", db_path)
