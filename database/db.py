import logging
import os
import sqlite3
from pathlib import Path

from migrations import apply_migrations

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


TASK_POOL_TABLES = (
    "tasks",
    "combo_state",
    "seen_tasks",
    "refresh_requests",
    "combo_tasks",
)


class DatabaseIntegrityError(RuntimeError):
    """Raised by assert_database_integrity when checks report failures."""

    def __init__(self, report):
        self.report = report
        details = "; ".join(report["errors"]) or "unknown integrity failure"
        super().__init__(f"Database integrity check failed: {details}")


def check_database_integrity(db_path=None):
    """Run read-only SQLite integrity and foreign-key checks on the task pool.

    The database is opened with SQLite URI ``mode=ro`` so checking never
    creates schema, migrates tables, or writes to the file. Failures are
    returned as a structured report whose entries include the database path.
    """
    path = Path(db_path or get_db_path())
    path_str = str(path)
    report = {
        "ok": False,
        "database_path": path_str,
        "integrity_check": [],
        "foreign_key_violations": [],
        "task_pool_violations": [],
        "errors": [],
    }

    def add_error(message):
        report["errors"].append(f"{path_str}: {message}")

    if not path.exists():
        add_error("database file does not exist")
        return report
    if not path.is_file():
        add_error("database path is not a file")
        return report

    uri = f"{path.resolve().as_uri()}?mode=ro"
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=30)
    except sqlite3.Error as exc:
        add_error(f"could not open database read-only: {exc}")
        return report

    try:
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            rows = conn.execute("PRAGMA integrity_check").fetchall()
        except sqlite3.Error as exc:
            add_error(f"SQLite integrity check could not run: {exc}")
            return report

        integrity_results = [str(row[0]) for row in rows]
        report["integrity_check"] = integrity_results
        if integrity_results != ["ok"]:
            if integrity_results:
                add_error(
                    "SQLite integrity_check failed: "
                    + "; ".join(integrity_results)
                )
            else:
                add_error("SQLite integrity_check returned no result")

        try:
            tables = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                ).fetchall()
            }
        except sqlite3.Error as exc:
            add_error(f"could not list database tables: {exc}")
            tables = set()

        missing_tables = [
            table for table in TASK_POOL_TABLES if table not in tables
        ]
        if missing_tables:
            add_error(
                "missing required task-pool table(s): "
                + ", ".join(missing_tables)
            )

        try:
            fk_rows = conn.execute("PRAGMA foreign_key_check").fetchall()
        except sqlite3.Error as exc:
            add_error(f"foreign-key check could not run: {exc}")
            fk_rows = []

        foreign_key_violations = [
            {
                "table": row[0],
                "rowid": row[1],
                "parent": row[2],
                "fkid": row[3],
            }
            for row in fk_rows
        ]
        report["foreign_key_violations"] = foreign_key_violations
        if foreign_key_violations:
            details = ", ".join(
                f"{item['table']} row {item['rowid']} -> {item['parent']}"
                for item in foreign_key_violations[:10]
            )
            add_error(f"foreign-key violations: {details}")

        if {"tasks", "combo_tasks"} <= tables:
            try:
                orphan_rows = conn.execute("""
                    SELECT ct.combo_key, ct.task_id
                    FROM combo_tasks AS ct
                    LEFT JOIN tasks AS t ON t.id = ct.task_id
                    WHERE t.id IS NULL
                    ORDER BY ct.combo_key, ct.task_id
                """).fetchall()
            except sqlite3.Error as exc:
                add_error(f"task-pool foreign-key check could not run: {exc}")
                orphan_rows = []
            task_pool_violations = [
                {"combo_key": row[0], "task_id": row[1]}
                for row in orphan_rows
            ]
            report["task_pool_violations"] = task_pool_violations
            if task_pool_violations:
                add_error(
                    "task-pool foreign-key violations: "
                    f"{len(task_pool_violations)} combo_tasks row(s) "
                    "reference missing tasks"
                )
    finally:
        conn.close()

    report["ok"] = not report["errors"]
    return report


def assert_database_integrity(db_path=None):
    """Return the integrity report or raise DatabaseIntegrityError."""
    report = check_database_integrity(db_path)
    if not report["ok"]:
        raise DatabaseIntegrityError(report)
    return report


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
        language TEXT,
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

    for column in ("discovered_at", "resolved_at", "language"):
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

    # ================= CAMPAIGN MANAGEMENT MIGRATIONS =================
    apply_migrations(conn)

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

    # Fair rotation cursor for broad-request sampling. Each concrete combo keeps
    # its own cursor/last_refresh in combo_state; this only rotates which window
    # of a broad expansion is selected next.
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS discovery_sampling (
        scope_key TEXT PRIMARY KEY,
        next_offset INTEGER NOT NULL DEFAULT 0,
        updated_at TEXT NOT NULL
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

    # ================= DISCOVERY METRICS =================
    # One structured row per discovery worker cycle (or single-run CLI pass).
    # Only allowlisted numeric and timestamp fields are stored; secrets and
    # free-form request data are never written here.
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS discovery_metrics (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        recorded_at TEXT NOT NULL,
        mode TEXT NOT NULL,
        started_at TEXT NOT NULL,
        finished_at TEXT NOT NULL,
        duration_ms REAL NOT NULL,
        query_count INTEGER NOT NULL,
        query_duration_ms REAL NOT NULL,
        successes INTEGER NOT NULL,
        failures INTEGER NOT NULL,
        queued_requests INTEGER NOT NULL,
        queued_requests_remaining INTEGER NOT NULL,
        tasks_saved INTEGER NOT NULL
    )
    """)

    # ================= EDIT FUNNEL ANALYTICS =================
    # Aggregate only: no usernames, QIDs, free-text form values, or per-user
    # request records. Rows are keyed by event, catalog task type, and UTC date.
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS edit_funnel_analytics_daily (
        event TEXT NOT NULL CHECK (
            event IN (
                'editor_opened',
                'editor_cancelled',
                'editor_submitted',
                'editor_succeeded',
                'editor_already_resolved',
                'editor_conflicted',
                'editor_failed'
            )
        ),
        task_type TEXT NOT NULL,
        metric_date TEXT NOT NULL,
        event_count INTEGER NOT NULL DEFAULT 0 CHECK (event_count >= 0),
        PRIMARY KEY (event, task_type, metric_date)
    )
    """)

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
    CREATE INDEX IF NOT EXISTS idx_combo_state_due
    ON combo_state (last_refresh)
    """)
    cursor.execute("""
    CREATE INDEX IF NOT EXISTS idx_refresh_requests_priority
    ON refresh_requests (priority, requested_at)
    """)
    cursor.execute("""
    CREATE INDEX IF NOT EXISTS idx_discovery_metrics_recorded_at
    ON discovery_metrics (recorded_at)
    """)
    cursor.execute("""
    CREATE INDEX IF NOT EXISTS idx_edit_funnel_analytics_retention
    ON edit_funnel_analytics_daily (metric_date)
    """)

    conn.commit()
    conn.close()
    _ensured_paths.add(db_path)
    logger.info("Database schema ensured at %s", db_path)
