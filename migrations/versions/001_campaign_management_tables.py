"""Create campaign management tables and upgrade legacy campaign rows.

Existing databases created by earlier Scout versions may already have a
minimal ``campaigns`` or ``campaign_task_types`` table. The upgrade is
deliberately idempotent and preserves all existing rows and task assignments.
"""

VERSION = "001_campaign_management_tables"
DESCRIPTION = "Create campaign management tables and upgrade legacy campaign columns"

REQUIRED_BASE_COLUMNS = frozenset({
    "id",
    "name",
    "description",
    "country",
    "geographic_scope",
    "topic",
    "position",
})

LEGACY_COLUMN_DEFINITIONS = (
    ("status", "TEXT NOT NULL DEFAULT 'published'"),
    ("is_published", "INTEGER NOT NULL DEFAULT 1"),
    ("start_date", "TEXT"),
    ("end_date", "TEXT"),
    ("image_url", "TEXT"),
    ("updated_at", "TEXT"),
    ("updated_by", "TEXT"),
    ("revision", "INTEGER NOT NULL DEFAULT 1"),
)


def _table_columns(conn, table):
    return {
        row[1]
        for row in conn.execute(f"PRAGMA table_info({table})").fetchall()
    }


def upgrade(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS campaigns (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            description TEXT NOT NULL,
            country TEXT NOT NULL,
            geographic_scope TEXT NOT NULL,
            topic TEXT NOT NULL,
            start_date TEXT,
            end_date TEXT,
            status TEXT NOT NULL DEFAULT 'published',
            image_url TEXT,
            position INTEGER NOT NULL,
            is_published INTEGER NOT NULL DEFAULT 1,
            updated_at TEXT,
            updated_by TEXT,
            revision INTEGER NOT NULL DEFAULT 1
        )
    """)

    columns = _table_columns(conn, "campaigns")
    missing_base = sorted(REQUIRED_BASE_COLUMNS - columns)
    if missing_base:
        raise RuntimeError(
            "Legacy campaigns table is missing required column(s): "
            + ", ".join(missing_base)
        )

    for column, definition in LEGACY_COLUMN_DEFINITIONS:
        if column not in columns:
            conn.execute(
                f"ALTER TABLE campaigns ADD COLUMN {column} {definition}"
            )

    conn.execute("""
        CREATE TABLE IF NOT EXISTS campaign_task_types (
            campaign_id TEXT NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
            task_type TEXT NOT NULL,
            position INTEGER NOT NULL,
            PRIMARY KEY (campaign_id, task_type),
            UNIQUE (campaign_id, position)
        )
    """)


def downgrade(conn):
    # Rollback is destructive: campaign definitions and their task assignments
    # are removed. Back up the SQLite file before running this downgrade.
    conn.execute("DROP TABLE IF EXISTS campaign_task_types")
    conn.execute("DROP TABLE IF EXISTS campaigns")
