import csv
import io
import json
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "edit_funnel_report.py"


def _seed_db(conn: sqlite3.Connection):
    """Seed the database with test data."""
    # Create test visits
    now = datetime.now(timezone.utc)
    yesterday = now - timedelta(days=1)
    week_ago = now - timedelta(days=7)
    month_ago = now - timedelta(days=30)

    # Insert visits (editor openings)
    visits = [
        ("user1", "Q1", now.isoformat()),
        ("user2", "Q1", now.isoformat()),
        ("user1", "Q2", now.isoformat()),
        ("user3", "Q3", yesterday.isoformat()),
        ("user1", "Q4", week_ago.isoformat()),
        ("user2", "Q5", month_ago.isoformat()),  # Outside 7-day window
    ]
    conn.executemany(
        "INSERT OR IGNORE INTO scout_visits (username, qid, first_seen) VALUES (?, ?, ?)",
        visits,
    )

    # Insert tasks with different task types
    tasks = [
        # task_type, qid, country, topic, resolved_at
        ("missing_birthdate", "Q1", "Nigeria", "musicians", now.isoformat()),
        ("missing_birthdate", "Q2", "Nigeria", "musicians", None),
        ("missing_deathdate", "Q3", "Ghana", "writers", now.isoformat()),
        ("missing_birthdate", "Q4", "Kenya", "musicians", None),
        ("missing_genre", "Q5", "Nigeria", "musicians", yesterday.isoformat()),
    ]
    for task_type, qid, country, topic, resolved_at in tasks:
        conn.execute(
            """
            INSERT INTO tasks (qid, label, country, topic, task_type, message, action,
                              property, difficulty, wikidata_url, fetched_at, resolved_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                qid,
                f"Item {qid}",
                country,
                "musicians" if task_type != "missing_deathdate" else "writers",
                task_type,
                "Missing info",
                "Add it",
                "P123",
                "beginner",
                f"https://www.wikidata.org/wiki/{qid}",
                datetime.now(timezone.utc).isoformat(),
                resolved_at,
            ),
        )

    # Insert campaigns
    conn.execute(
        """
        INSERT INTO campaigns (id, name, country, topic)
        VALUES ('campaign1', 'Test Campaign 1', 'Nigeria', 'musicians')
        """
    )
    conn.execute(
        """
        INSERT INTO campaigns (id, name, country, topic)
        VALUES ('campaign2', 'Test Campaign 2', 'Ghana', 'writers')
        """
    )

    # Insert campaign analytics (task opens)
    today = datetime.now(timezone.utc).date().isoformat()
    conn.execute(
        """
        INSERT INTO campaign_analytics_daily (campaign_id, metric, metric_date, event_count)
        VALUES ('campaign1', 'task_open', ?, 5)
        """,
        (today,),
    )
    conn.execute(
        """
        INSERT INTO campaign_analytics_daily (campaign_id, metric, metric_date, event_count)
        VALUES ('campaign2', 'task_open', ?, 3)
        """,
        (today,),
    )

    # Link campaigns to task types
    conn.execute(
        """
        INSERT INTO campaign_task_types (campaign_id, task_type, position)
        VALUES ('campaign1', 'missing_birthdate', 0)
        """
    )
    conn.execute(
        """
        INSERT INTO campaign_task_types (campaign_id, task_type, position)
        VALUES ('campaign1', 'missing_genre', 1)
        """
    )
    conn.execute(
        """
        INSERT INTO campaign_task_types (campaign_id, task_type, position)
        VALUES ('campaign2', 'missing_deathdate', 0)
        """
    )

    conn.commit()


@pytest.fixture
def temp_db(tmp_path):
    db_path = tmp_path / "test_funnel.db"
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")

    # Create schema (simplified from ensure_schema)
    conn.execute("""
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
    conn.execute("""
        CREATE TABLE IF NOT EXISTS scout_visits (
            username TEXT NOT NULL,
            qid TEXT NOT NULL,
            first_seen TEXT NOT NULL,
            PRIMARY KEY (username, qid)
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS campaigns (
            id TEXT PRIMARY KEY,
            name TEXT,
            country TEXT,
            topic TEXT
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS campaign_task_types (
            campaign_id TEXT NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
            task_type TEXT NOT NULL,
            position INTEGER NOT NULL,
            PRIMARY KEY (campaign_id, task_type)
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS campaign_analytics_daily (
            campaign_id TEXT NOT NULL,
            metric TEXT NOT NULL,
            metric_date TEXT NOT NULL,
            event_count INTEGER NOT NULL DEFAULT 0 CHECK (event_count >= 0),
            PRIMARY KEY (campaign_id, metric, metric_date)
        )
    """)

    _seed_db(conn)
    conn.close()

    return str(db_path)


def _run_script(db_path: str, *args: str) -> subprocess.CompletedProcess:
    """Run the edit_funnel_report.py script and return the result."""
    cmd = [
        sys.executable,
        str(SCRIPT),
        "--db-path",
        db_path,
        *args,
    ]
    return subprocess.run(cmd, capture_output=True, text=True, timeout=30)


def test_script_runs_and_outputs_table(temp_db):
    result = _run_script(temp_db, "--format", "table", "--days", "7")
    assert result.returncode == 0
    output = result.stdout
    assert "Task Type" in output
    assert "Label" in output
    assert "Editor Openings" in output
    assert "Task Opens" in output
    assert "Completions" in output
    assert "missing_birthdate" in output
    assert "missing_deathdate" in output
    assert "missing_genre" in output
    assert "TOTAL" in output


def test_script_outputs_csv(temp_db):
    result = _run_script(temp_db, "--format", "csv", "--days", "7")
    assert result.returncode == 0
    output = result.stdout
    reader = csv.DictReader(io.StringIO(output))
    rows = list(reader)
    assert len(rows) >= 4  # missing_birthdate, missing_deathdate, missing_genre, TOTAL
    assert rows[0]["task_type"] == "missing_birthdate"
    assert "editor_openings" in rows[0]
    assert "completions" in rows[0]


def test_script_outputs_json(temp_db):
    result = _run_script(temp_db, "--format", "json", "--days", "7")
    assert result.returncode == 0
    output = result.stdout
    data = json.loads(output)
    assert "generated_at" in data
    assert "report" in data
    assert "note" in data
    assert len(data["report"]) >= 4


def test_script_respects_days_parameter(temp_db):
    # 7-day window should include recent visits but not month-old ones
    result7 = _run_script(temp_db, "--format", "csv", "--days", "7")
    reader7 = csv.DictReader(io.StringIO(result7.stdout))
    rows7 = {row["task_type"]: int(row["editor_openings"]) for row in csv.DictReader(io.StringIO(result7.stdout))}

    # 30-day window should include the month-old visit
    result30 = _run_script(temp_db, "--format", "csv", "--days", "30")
    rows30 = {row["task_type"]: int(row["editor_openings"]) for row in csv.DictReader(io.StringIO(result30.stdout))}

    # missing_genre has a visit from month_ago (30 days ago)
    # It should be in 30-day window but not 7-day window
    assert rows7.get("missing_genre", 0) == 0 or rows7.get("missing_genre", 0) < rows30.get("missing_genre", 0)


def test_script_outputs_to_file(temp_db, tmp_path):
    output_file = tmp_path / "report.csv"
    result = _run_script(temp_db, "--format", "csv", "--days", "7", "--output", str(output_file))
    assert result.returncode == 0
    assert output_file.exists()
    content = output_file.read_text(encoding="utf-8")
    assert "missing_birthdate" in content


def test_script_handles_missing_db(tmp_path):
    missing_db = tmp_path / "nonexistent.db"
    result = _run_script(str(missing_db), "--days", "7")
    assert result.returncode == 1
    assert "Database not found" in result.stderr


def test_report_contains_expected_task_types(temp_db):
    result = _run_script(temp_db, "--format", "json", "--days", "7")
    data = json.loads(result.stdout)
    task_types = {r["task_type"] for r in data["report"]}
    assert "missing_birthdate" in task_types
    assert "missing_deathdate" in task_types
    assert "missing_genre" in task_types
    assert "TOTAL" in task_types


def test_totals_row_sums_correctly(temp_db):
    result = _run_script(temp_db, "--format", "json", "--days", "7")
    data = json.loads(result.stdout)
    total_row = next(r for r in data["report"] if r["task_type"] == "TOTAL")
    other_rows = [r for r in data["report"] if r["task_type"] != "TOTAL"]

    assert total_row["editor_openings"] == sum(r["editor_openings"] for r in other_rows)
    assert total_row["task_opens"] == sum(r["task_opens"] for r in other_rows)
    assert total_row["completions"] == sum(r["completions"] for r in other_rows)


def test_rates_are_calculated_correctly(temp_db):
    result = _run_script(temp_db, "--format", "json", "--days", "7")
    data = json.loads(result.stdout)
    for row in data["report"]:
        if row["task_type"] == "TOTAL":
            continue
        if row["editor_openings"] > 0:
            expected = round(row["task_opens"] / row["editor_openings"] * 100, 1)
            assert row["visit_to_open_pct"] == expected
        if row["task_opens"] > 0:
            expected = round(row["completions"] / row["task_opens"] * 100, 1)
            assert row["open_to_complete_pct"] == expected
        if row["editor_openings"] > 0:
            expected = round(row["completions"] / row["editor_openings"] * 100, 1)
            assert row["visit_to_complete_pct"] == expected