"""Remember which Wikidata items a signed-in editor opened from Scout.

Scout cannot see which edits a user makes on Wikidata, so the contributions
page uses these visits to keep the history focused on items that came from
Scout tasks.
"""

from datetime import datetime, timezone

from database.db import ensure_schema, get_connection


def record_visit(username, qid, first_seen=None):
    """Record that the user opened a task, keeping the earliest visit."""
    if not username or not qid:
        return
    ensure_schema()
    seen_at = first_seen or datetime.now(timezone.utc).isoformat()
    conn = get_connection()
    try:
        conn.execute(
            """
            INSERT OR IGNORE INTO scout_visits (username, qid, first_seen)
            VALUES (?, ?, ?)
            """,
            (username, qid, seen_at),
        )
        conn.commit()
    finally:
        conn.close()


def get_visit_map(username):
    """Return {qid: first_seen} for every task the user opened from Scout."""
    if not username:
        return {}
    ensure_schema()
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT qid, first_seen FROM scout_visits WHERE username = ?",
            (username,),
        ).fetchall()
        return {row["qid"]: row["first_seen"] for row in rows}
    finally:
        conn.close()
