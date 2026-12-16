"""Privacy-preserving, campaign-level analytics aggregates.

Only daily counter rows are stored. No per-event user, IP, or token data is
written for campaign analytics.
"""

from contextlib import closing
from datetime import date, datetime, timedelta, timezone

from database.db import ensure_schema, get_connection
from services.campaigns import get_campaigns
from services.country_service import resolve_country
from services.property_catalog import task_labels


ANALYTICS_RETENTION_DAYS = 90
RETENTION_WINDOW_DAYS = ANALYTICS_RETENTION_DAYS - 1


def _utc_today():
    return datetime.now(timezone.utc).date()


def _prune_metrics(conn, metric_date):
    retention_start = (
        date.fromisoformat(metric_date) - timedelta(days=RETENTION_WINDOW_DAYS)
    ).isoformat()
    conn.execute(
        "DELETE FROM campaign_analytics_daily WHERE metric_date < ?",
        (retention_start,),
    )


def _increment_metric(conn, campaign_id, metric, metric_date):
    conn.execute(
        """
        INSERT INTO campaign_analytics_daily (
            campaign_id, metric, metric_date, event_count
        ) VALUES (?, ?, ?, 1)
        ON CONFLICT(campaign_id, metric, metric_date)
        DO UPDATE SET event_count = event_count + 1
        """,
        (campaign_id, metric, metric_date),
    )


def record_campaign_view(campaign_id):
    """Count one request to a published campaign's public detail page."""
    ensure_schema()
    metric_date = _utc_today().isoformat()
    with closing(get_connection()) as conn:
        with conn:
            exists = conn.execute(
                "SELECT 1 FROM campaigns WHERE id = ? AND is_published = 1",
                (campaign_id,),
            ).fetchone()
            if exists is None:
                return False
            _prune_metrics(conn, metric_date)
            _increment_metric(conn, campaign_id, "campaign_view", metric_date)
    return True


def record_campaign_task_open(campaign_id, qid):
    """Count a valid signed-in task-link click from a public campaign page."""
    ensure_schema()
    metric_date = _utc_today().isoformat()
    with closing(get_connection()) as conn:
        with conn:
            campaign = conn.execute(
                """
                SELECT id, country, topic, is_published
                FROM campaigns WHERE id = ?
                """,
                (campaign_id,),
            ).fetchone()
            if campaign is None or not campaign["is_published"]:
                return False

            resolved = resolve_country(campaign["country"])
            if not resolved:
                return False

            if resolved["qid"] == "ALL":
                match = conn.execute(
                    """
                    SELECT EXISTS(
                        SELECT 1
                        FROM campaigns AS c
                        JOIN campaign_task_types AS ct
                          ON ct.campaign_id = c.id
                        JOIN tasks AS t
                          ON t.task_type = ct.task_type
                         AND t.topic = c.topic
                        WHERE c.id = ?
                          AND c.is_published = 1
                          AND t.qid = ?
                    )
                    """,
                    (campaign_id, qid),
                ).fetchone()[0]
            else:
                match = conn.execute(
                    """
                    SELECT EXISTS(
                        SELECT 1
                        FROM campaigns AS c
                        JOIN campaign_task_types AS ct
                          ON ct.campaign_id = c.id
                        JOIN tasks AS t
                          ON t.task_type = ct.task_type
                         AND t.topic = c.topic
                         AND t.country = ?
                        WHERE c.id = ?
                          AND c.is_published = 1
                          AND t.qid = ?
                    )
                    """,
                    (resolved["name"], campaign_id, qid),
                ).fetchone()[0]
            if not match:
                return False

            _prune_metrics(conn, metric_date)
            _increment_metric(conn, campaign_id, "task_open", metric_date)
    return True


def _list_metric_totals(period_start):
    ensure_schema()
    with closing(get_connection()) as conn:
        with conn:
            _prune_metrics(conn, _utc_today().isoformat())
            rows = conn.execute(
                """
                SELECT campaign_id, metric, SUM(event_count) AS event_count
                FROM campaign_analytics_daily
                WHERE metric_date >= ?
                GROUP BY campaign_id, metric
                """,
                (period_start,),
            ).fetchall()
    totals = {}
    fields = {
        "campaign_view": "campaign_views",
        "task_open": "task_opens",
    }
    for row in rows:
        campaign_totals = totals.setdefault(
            row["campaign_id"],
            {"campaign_views": 0, "task_opens": 0},
        )
        campaign_totals[fields[row["metric"]]] = row["event_count"]
    return totals


def _resolved_task_breakdown(
    campaign_id,
    resolved_country,
    topic,
    period_start,
    period_end_exclusive,
):
    ensure_schema()
    with closing(get_connection()) as conn:
        if resolved_country["qid"] == "ALL":
            rows = conn.execute(
                """
                SELECT t.task_type, COUNT(DISTINCT t.id) AS task_count
                FROM campaigns AS c
                JOIN campaign_task_types AS ct ON ct.campaign_id = c.id
                JOIN tasks AS t
                  ON t.task_type = ct.task_type
                 AND t.topic = ?
                WHERE c.id = ?
                  AND t.resolved_at >= ?
                  AND t.resolved_at < ?
                GROUP BY t.task_type
                """,
                (
                    topic,
                    campaign_id,
                    period_start,
                    period_end_exclusive,
                ),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT t.task_type, COUNT(DISTINCT t.id) AS task_count
                FROM campaigns AS c
                JOIN campaign_task_types AS ct ON ct.campaign_id = c.id
                JOIN tasks AS t
                  ON t.task_type = ct.task_type
                 AND t.country = ?
                 AND t.topic = ?
                WHERE c.id = ?
                  AND t.resolved_at >= ?
                  AND t.resolved_at < ?
                GROUP BY t.task_type
                """,
                (
                    resolved_country["name"],
                    topic,
                    campaign_id,
                    period_start,
                    period_end_exclusive,
                ),
            ).fetchall()
    return {row["task_type"]: row["task_count"] for row in rows}


def get_campaign_analytics_report():
    today = _utc_today()
    period_start = today - timedelta(days=RETENTION_WINDOW_DAYS)
    period_end_exclusive = today + timedelta(days=1)
    totals = _list_metric_totals(period_start.isoformat())
    labels = task_labels()

    campaigns = []
    for campaign in get_campaigns(include_unpublished=True):
        campaign_totals = totals.get(
            campaign["id"],
            {"campaign_views": 0, "task_opens": 0},
        )
        resolved = resolve_country(campaign["country"])
        completion_counts = {}
        if resolved:
            completion_counts = _resolved_task_breakdown(
                campaign["id"],
                resolved,
                campaign["topic"],
                period_start.isoformat(),
                period_end_exclusive.isoformat(),
            )
        task_breakdown = [
            {
                "task_type": task_type,
                "label": labels.get(
                    task_type,
                    task_type.replace("_", " ").title(),
                ),
                "completions": completion_counts.get(task_type, 0),
            }
            for task_type in campaign["task_types"]
        ]
        campaigns.append(
            {
                "campaign_id": campaign["id"],
                "name": campaign["name"],
                "status": campaign["status"],
                "campaign_views": campaign_totals["campaign_views"],
                "task_opens": campaign_totals["task_opens"],
                "task_completions": sum(
                    item["completions"] for item in task_breakdown
                ),
                "task_breakdown": task_breakdown,
            }
        )

    return {
        "period_start": period_start.isoformat(),
        "period_end": today.isoformat(),
        "campaigns": campaigns,
    }
