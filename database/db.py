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
    return conn


def ensure_schema():
    db_path = get_db_path()
    if db_path in _ensured_paths:
        return
    os.makedirs(os.path.dirname(db_path), exist_ok=True)

    conn = sqlite3.connect(db_path, timeout=30)
    cursor = conn.cursor()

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
        UNIQUE (qid, task_type)
    )
    """)

    # ================= MIGRATION: legacy tables without fetched_at =================
    columns = {row[1] for row in cursor.execute("PRAGMA table_info(tasks)")}

    if "fetched_at" not in columns:
        logger.info("Migrating tasks table: adding fetched_at column")
        cursor.execute("ALTER TABLE tasks ADD COLUMN fetched_at TEXT")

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

    # ================= INDEXES =================
    cursor.execute("""
    CREATE INDEX IF NOT EXISTS idx_tasks_combo
    ON tasks (country, topic, task_type)
    """)

    conn.commit()
    conn.close()
    _ensured_paths.add(db_path)
    logger.info("Database schema ensured at %s", db_path)
