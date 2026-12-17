"""Create daily campaign analytics aggregates and retention index."""

VERSION = "003_campaign_analytics_daily"
DESCRIPTION = "Create daily campaign analytics table and retention index"


def upgrade(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS campaign_analytics_daily (
            campaign_id TEXT NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
            metric TEXT NOT NULL CHECK (
                metric IN ('campaign_view', 'task_open')
            ),
            metric_date TEXT NOT NULL,
            event_count INTEGER NOT NULL DEFAULT 0 CHECK (event_count >= 0),
            PRIMARY KEY (campaign_id, metric, metric_date)
        )
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_campaign_analytics_retention
        ON campaign_analytics_daily (metric_date)
    """)


def downgrade(conn):
    conn.execute("DROP INDEX IF EXISTS idx_campaign_analytics_retention")
    conn.execute("DROP TABLE IF EXISTS campaign_analytics_daily")
