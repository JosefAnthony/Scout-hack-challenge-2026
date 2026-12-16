"""Create the campaign publication audit table."""

VERSION = "002_campaign_publication_history"
DESCRIPTION = "Create campaign publication history table"


def upgrade(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS campaign_publication_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            campaign_id TEXT NOT NULL REFERENCES campaigns(id),
            action TEXT NOT NULL CHECK (action IN ('published', 'unpublished')),
            actor_username TEXT NOT NULL,
            changed_at TEXT NOT NULL
        )
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_campaign_publication_history_campaign
        ON campaign_publication_history (campaign_id, id DESC)
    """)


def downgrade(conn):
    conn.execute(
        "DROP INDEX IF EXISTS idx_campaign_publication_history_campaign"
    )
    conn.execute("DROP TABLE IF EXISTS campaign_publication_history")
