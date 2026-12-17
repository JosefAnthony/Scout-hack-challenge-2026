"""Release smoke check for Scout.

Usage:
    python tests/release_smoke.py

The command creates a clean temporary SQLite database, initializes the schema,
renders the home page, lists countries, and requests one task through the task
API with mocked Wikidata responses. It never touches ``data/tasks.db`` and
never makes a live network request. Any failed check results in a non-zero
exit status.
"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

TASK_QID = "Q42"
TASK_LABEL = "Douglas Adams"
REQUIRED_TABLES = {
    "campaigns",
    "campaign_publication_history",
    "campaign_task_types",
    "combo_state",
    "combo_tasks",
    "countries",
    "refresh_requests",
    "scout_visits",
    "seen_tasks",
    "task_searches",
    "tasks",
    "user_preferences",
}


class SmokeCheckError(RuntimeError):
    """Raised when a release smoke check does not meet expectations."""


def _require(condition, message):
    if not condition:
        raise SmokeCheckError(message)


def _fake_response(payload):
    response = mock.Mock()
    response.status_code = 200
    response.text = json.dumps(payload)
    response.json.return_value = payload
    return response


def _mock_requests_get(url, **kwargs):
    """Return deterministic WDQS and wbgetentities responses for the check."""
    if url == "https://query.wikidata.org/sparql":
        return _fake_response({
            "results": {
                "bindings": [{
                    "item": {
                        "type": "uri",
                        "value": f"http://www.wikidata.org/entity/{TASK_QID}",
                    },
                }],
            },
        })
    if url == "https://www.wikidata.org/w/api.php":
        return _fake_response({
            "entities": {
                TASK_QID: {
                    "id": TASK_QID,
                    "labels": {
                        "en": {"language": "en", "value": TASK_LABEL},
                    },
                    "descriptions": {
                        "en": {
                            "language": "en",
                            "value": "English writer and humorist",
                        },
                    },
                    # No P569 claim, so the missing-birthdate gap stays open.
                    "claims": {},
                },
            },
        })
    raise AssertionError(f"Unexpected network request during smoke check: {url}")


def _check_schema(db_path):
    from database.db import ensure_schema

    ensure_schema()

    _require(Path(db_path).is_file(), f"Schema check did not create {db_path}")
    conn = sqlite3.connect(db_path)
    try:
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        task_count = conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0]
    finally:
        conn.close()

    missing = sorted(REQUIRED_TABLES - tables)
    _require(not missing, f"Schema is missing tables: {', '.join(missing)}")
    _require(task_count == 0, "Temporary database was not clean after schema init")


def _check_home_page(client):
    response = client.get("/")
    _require(
        response.status_code == 200,
        f"GET / returned HTTP {response.status_code}",
    )
    body = response.get_data(as_text=True).lower()
    _require("<html" in body, "Home page response did not contain HTML")
    _require("<title" in body, "Home page response did not contain a title")


def _check_countries(client):
    response = client.get("/api/tasks/countries")
    _require(
        response.status_code == 200,
        f"GET /api/tasks/countries returned HTTP {response.status_code}",
    )
    countries = response.get_json()
    _require(
        isinstance(countries, list) and countries,
        "Country listing was not a non-empty JSON array",
    )
    _require(
        countries[0].get("qid") == "Q15",
        "Country listing did not start with Africa (Q15)",
    )
    _require(
        any(country.get("qid") == "Q1033" for country in countries),
        "Country listing did not include Nigeria (Q1033)",
    )


def _check_mocked_task_request(client):
    with mock.patch("requests.get", side_effect=_mock_requests_get):
        response = client.get(
            "/api/tasks/?country=nigeria&topic=musicians"
            "&type=missing_birthdate&limit=1"
        )

    _require(
        response.status_code == 200,
        f"GET /api/tasks returned HTTP {response.status_code}: "
        f"{response.get_data(as_text=True)[:200]}",
    )
    payload = response.get_json()
    _require(isinstance(payload, dict), "Task response was not a JSON object")
    tasks = payload.get("tasks")
    _require(
        isinstance(tasks, list) and len(tasks) == 1,
        f"Expected one mocked task, got {len(tasks) if isinstance(tasks, list) else tasks!r}",
    )

    task = tasks[0]
    _require(task.get("qid") == TASK_QID, f"Expected task {TASK_QID}, got {task.get('qid')!r}")
    _require(task.get("label") == TASK_LABEL, f"Expected label {TASK_LABEL!r}, got {task.get('label')!r}")
    _require(
        task.get("taskType") == "missing_birthdate",
        f"Expected taskType 'missing_birthdate', got {task.get('taskType')!r}",
    )
    _require(
        task.get("labelLanguage") == "en",
        f"Expected labelLanguage 'en', got {task.get('labelLanguage')!r}",
    )


def run_smoke():
    """Run all release checks against a fresh temporary database."""
    passed = []
    with tempfile.TemporaryDirectory(prefix="scout-release-smoke-") as tmp_dir:
        db_path = Path(tmp_dir) / "tasks.db"
        previous_db_path = os.environ.get("SCOUT_DB_PATH")
        os.environ["SCOUT_DB_PATH"] = str(db_path)
        try:
            _check_schema(db_path)
            passed.append("schema initialization")

            import app as flask_app
            flask_app.app.config["TESTING"] = True
            with flask_app.app.test_client() as client:
                _check_home_page(client)
                passed.append("home page rendering")
                _check_countries(client)
                passed.append("country listing")
                _check_mocked_task_request(client)
                passed.append("mocked task request")
        finally:
            if previous_db_path is None:
                os.environ.pop("SCOUT_DB_PATH", None)
            else:
                os.environ["SCOUT_DB_PATH"] = previous_db_path
    return passed


def main():
    try:
        passed = run_smoke()
    except Exception as exc:
        print(f"FAIL: release smoke check failed: {exc}", file=sys.stderr)
        return 1

    for label in passed:
        print(f"PASS: {label}")
    print("Release smoke checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
