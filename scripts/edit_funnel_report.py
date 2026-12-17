#!/usr/bin/env python3
"""
Edit-Funnel Metrics Report

Lightweight script to summarize inline editing funnel activity by task type.

The report shows editor openings (visits), task opens, and completions by task type.
Since edits occur on Wikidata, submissions and errors are not directly trackable;
the report focuses on what can be measured from local analytics data.

Usage:
    python scripts/edit_funnel_report.py [--format table|csv|json] [--days N] [--output FILE]

Environment:
    SCOUT_DB_PATH - path to the SQLite database (default: data/tasks.db)
"""

import argparse
import csv
import json
import os
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


def get_db_path() -> str:
    """Get the database path from environment or default."""
    return os.environ.get(
        "SCOUT_DB_PATH",
        str(Path(__file__).resolve().parents[1] / "data" / "tasks.db"),
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate edit-funnel metrics report by task type."
    )
    parser.add_argument(
        "--format",
        choices=["table", "csv", "json"],
        default="table",
        help="Output format (default: table)",
    )
    parser.add_argument(
        "--days",
        type=int,
        default=90,
        help="Lookback period in days (default: 90)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="Write output to file instead of stdout",
    )
    parser.add_argument(
        "--db-path",
        type=Path,
        help="Override database path (default: SCOUT_DB_PATH or data/tasks.db)",
    )
    return parser.parse_args()


def get_connection(db_path: str) -> sqlite3.Connection:
    """Get a database connection with row factory."""
    conn = sqlite3.connect(db_path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def get_task_type_labels() -> dict[str, str]:
    """Return human-readable labels for task types."""
    # These match the labels used in the property catalog
    return {
        "missing_birthdate": "Missing birth date",
        "missing_deathdate": "Missing death date",
        "missing_gender": "Missing gender",
        "missing_country": "Missing country of citizenship",
        "missing_occupation": "Missing occupation",
        "missing_genre": "Missing genre",
        "missing_place_of_birth": "Missing place of birth",
        "missing_place_of_death": "Missing place of death",
        "missing_image": "Missing image",
        "missing_reference": "Missing reference",
        "missing_description": "Missing description",
        "missing_ethnic_group": "Missing ethnic group",
        "missing_religion": "Missing religion",
        "missing_award": "Missing award",
        "missing_spouse": "Missing spouse",
        "missing_children": "Missing children",
        "missing_father": "Missing father",
        "missing_mother": "Missing mother",
        "missing_sibling": "Missing sibling",
        "missing_sports_team": "Missing sports team",
        "missing_position": "Missing position",
        "missing_educated_at": "Missing educated at",
        "missing_work_location": "Missing work location",
        "missing_employer": "Missing employer",
        "missing_academic_degree": "Missing academic degree",
        "missing_doctoral_advisor": "Missing doctoral advisor",
        "missing_director": "Missing director",
        "missing_screenwriter": "Missing screenwriter",
        "missing_composer": "Missing composer",
    }


def fetch_visits_by_task_type(conn: sqlite3.Connection, days: int) -> dict[str, int]:
    """Count unique visits (editor openings) per task type in the last N days."""
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    rows = conn.execute(
        """
        SELECT t.task_type, COUNT(DISTINCT v.username) AS visit_count
        FROM scout_visits v
        JOIN tasks t ON t.qid = v.qid
        WHERE v.first_seen >= ?
        GROUP BY t.task_type
        """,
        (cutoff,),
    ).fetchall()
    return {row["task_type"]: row["visit_count"] for row in rows}


def fetch_task_opens_by_task_type(conn: sqlite3.Connection, days: int) -> dict[str, int]:
    """Count task opens from campaign analytics in the last N days."""
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).date().isoformat()
    rows = conn.execute(
        """
        SELECT t.task_type, SUM(a.event_count) AS open_count
        FROM campaign_analytics_daily a
        JOIN campaign_task_types ct ON ct.campaign_id = a.campaign_id
        JOIN tasks t ON t.task_type = ct.task_type
        WHERE a.metric = 'task_open'
          AND a.metric_date >= ?
        GROUP BY t.task_type
        """,
        (cutoff,),
    ).fetchall()
    return {row["task_type"]: row["open_count"] for row in rows}


def fetch_completions_by_task_type(conn: sqlite3.Connection, days: int) -> dict[str, int]:
    """Count task completions (resolved tasks) per task type in the last N days."""
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    rows = conn.execute(
        """
        SELECT task_type, COUNT(DISTINCT qid) AS completion_count
        FROM tasks
        WHERE resolved_at IS NOT NULL
          AND resolved_at >= ?
        GROUP BY task_type
        """,
        (cutoff,),
    ).fetchall()
    return {row["task_type"]: row["completion_count"] for row in rows}


def fetch_all_task_types(conn: sqlite3.Connection) -> set[str]:
    """Get all known task types from the tasks table."""
    rows = conn.execute(
        "SELECT DISTINCT task_type FROM tasks WHERE task_type IS NOT NULL"
    ).fetchall()
    return {row["task_type"] for row in rows}


def build_report(
    conn: sqlite3.Connection,
    days: int,
) -> list[dict[str, Any]]:
    """Build the edit-funnel report data."""
    labels = get_task_type_labels()

    visits = fetch_visits_by_task_type(conn, days)
    opens = fetch_task_opens_by_task_type(conn, days)
    completions = fetch_completions_by_task_type(conn, days)
    all_task_types = fetch_all_task_types(conn)

    # Combine all task types seen in any metric
    all_types = all_task_types | set(visits) | set(opens) | set(completions)

    report = []
    for task_type in sorted(all_types):
        visit_count = visits.get(task_type, 0)
        open_count = opens.get(task_type, 0)
        completion_count = completions.get(task_type, 0)

        # Calculate funnel rates (avoid division by zero)
        visit_to_open = (
            (open_count / visit_count * 100) if visit_count > 0 else 0.0
        )
        open_to_complete = (
            (completion_count / open_count * 100) if open_count > 0 else 0.0
        )
        visit_to_complete = (
            (completion_count / visit_count * 100) if visit_count > 0 else 0.0
        )

        report.append(
            {
                "task_type": task_type,
                "label": labels.get(
                    task_type, task_type.replace("_", " ").title()
                ),
                "editor_openings": visit_count,
                "task_opens": open_count,
                "completions": completion_count,
                "visit_to_open_pct": round(visit_to_open, 1),
                "open_to_complete_pct": round(open_to_complete, 1),
                "visit_to_complete_pct": round(visit_to_complete, 1),
            }
        )

    # Add totals row
    total_visits = sum(r["editor_openings"] for r in report)
    total_opens = sum(r["task_opens"] for r in report)
    total_completions = sum(r["completions"] for r in report)
    total_visit_to_open = (
        (total_opens / total_visits * 100) if total_visits > 0 else 0.0
    )
    total_open_to_complete = (
        (total_completions / total_opens * 100) if total_opens > 0 else 0.0
    )
    total_visit_to_complete = (
        (total_completions / total_visits * 100) if total_visits > 0 else 0.0
    )

    report.append(
        {
            "task_type": "TOTAL",
            "label": "All task types",
            "editor_openings": total_visits,
            "task_opens": total_opens,
            "completions": total_completions,
            "visit_to_open_pct": round(total_visit_to_open, 1),
            "open_to_complete_pct": round(total_open_to_complete, 1),
            "visit_to_complete_pct": round(total_visit_to_complete, 1),
        }
    )

    return report


def print_table(report: list[dict[str, Any]]) -> str:
    """Format report as a pretty table."""
    headers = [
        "Task Type",
        "Label",
        "Editor Openings",
        "Task Opens",
        "Completions",
        "Visit->Open %",
        "Open->Complete %",
        "Visit->Complete %",
    ]
    rows = []
    for r in report:
        rows.append(
            [
                r["task_type"],
                r["label"],
                str(r["editor_openings"]),
                str(r["task_opens"]),
                str(r["completions"]),
                f"{r['visit_to_open_pct']:.1f}%",
                f"{r['open_to_complete_pct']:.1f}%",
                f"{r['visit_to_complete_pct']:.1f}%",
            ]
        )

    # Calculate column widths
    col_widths = [len(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            col_widths[i] = max(col_widths[i], len(cell))

    # Build table
    lines = []
    # Header
    header_line = " | ".join(h.ljust(w) for h, w in zip(headers, col_widths))
    separator = "-+-".join("-" * w for w in col_widths)
    lines.append(header_line)
    lines.append(separator)
    for row in rows:
        lines.append(" | ".join(cell.ljust(w) for cell, w in zip(row, col_widths)))

    # Add note
    lines.append("")
    lines.append(
        "Note: Submissions and errors are not directly trackable as edits occur on Wikidata."
    )
    lines.append(
        "Editor openings = unique Scout visits to task items. Task opens = campaign task-link clicks."
    )
    lines.append("Completions = cached tasks marked resolved. Rates are percentages of prior stage.")

    return "\n".join(lines)


def write_csv(report: list[dict[str, Any]], output: Path | None = None) -> str:
    """Write report as CSV."""
    fieldnames = [
        "task_type",
        "label",
        "editor_openings",
        "task_opens",
        "completions",
        "visit_to_open_pct",
        "open_to_complete_pct",
        "visit_to_complete_pct",
    ]
    output_file = output.open("w", newline="", encoding="utf-8") if output else sys.stdout
    try:
        writer = csv.DictWriter(output_file, fieldnames=fieldnames)
        writer.writeheader()
        for row in report:
            writer.writerow(row)
    finally:
        if output:
            output_file.close()
    return ""


def write_json(report: list[dict[str, Any]], output: Path | None = None) -> str:
    """Write report as JSON."""
    output_data = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "report": report,
        "note": (
            "Submissions and errors are not directly trackable as edits occur on Wikidata. "
            "Editor openings = unique Scout visits to task items. "
            "Task opens = campaign task-link clicks. "
            "Completions = cached tasks marked resolved."
        ),
    }
    if output:
        output.write_text(json.dumps(output_data, indent=2), encoding="utf-8")
        return ""
    return json.dumps(output_data, indent=2)


def main() -> int:
    args = parse_args()

    db_path = str(args.db_path) if args.db_path else get_db_path()
    if not os.path.exists(db_path):
        print(f"Error: Database not found at {db_path}", file=sys.stderr)
        return 1

    try:
        conn = get_connection(db_path)
        report = build_report(conn, args.days)
        conn.close()
    except sqlite3.Error as e:
        print(f"Database error: {e}", file=sys.stderr)
        return 1

    if args.format == "table":
        output = print_table(report)
    elif args.format == "csv":
        output = write_csv(report, args.output)
    else:  # json
        output = write_json(report, args.output)

    if output and not args.output:
        print(output)

    if args.output and args.format != "table":
        print(f"Report written to {args.output}")

    return 0


if __name__ == "__main__":
    sys.exit(main())