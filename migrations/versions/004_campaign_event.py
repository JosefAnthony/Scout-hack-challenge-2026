"""Add optional event label column to campaigns."""

VERSION = "004_campaign_event"
DESCRIPTION = "Add optional event label column to campaigns"


def _table_columns(conn):
    return {
        row[1]
        for row in conn.execute("PRAGMA table_info(campaigns)").fetchall()
    }


def upgrade(conn):
    if "event" not in _table_columns(conn):
        conn.execute("ALTER TABLE campaigns ADD COLUMN event TEXT")


def downgrade(conn):
    if "event" in _table_columns(conn):
        conn.execute("ALTER TABLE campaigns DROP COLUMN event")
