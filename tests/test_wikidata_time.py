"""Tests for the missing_birthdate date input (Wikidata time conversion)."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
HELPER = ROOT / "static" / "wikidata-time.js"
EDITOR = ROOT / "static" / "task-editor.js"
INDEX = ROOT / "templates" / "index.html"

NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="Node.js is not installed")

# The helper is run with a fixed "today" so the future-date checks are stable.
NODE_SCRIPT = (
    "const api = require(process.argv[1]);"
    "const now = new Date(Date.UTC(2026, 11, 17));"
    "const parts = JSON.parse(process.argv[2]);"
    "console.log(JSON.stringify(api.fromParts(parts, { now })));"
)


def from_parts(parts):
    done = subprocess.run(
        [NODE, "-e", NODE_SCRIPT, str(HELPER), json.dumps(parts)],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    return json.loads(done.stdout)


# ================= SUCCESSFUL CONVERSIONS =================

@needs_node
def test_full_date_uses_day_precision():
    result = from_parts({"year": "1990", "month": "5", "day": "17"})
    assert result["ok"] is True
    assert result["value"]["time"] == "+1990-05-17T00:00:00Z"
    assert result["value"]["precision"] == 11
    assert result["precisionName"] == "day"


@needs_node
def test_month_only_uses_month_precision():
    result = from_parts({"year": "1990", "month": "5", "day": ""})
    assert result["ok"] is True
    assert result["value"]["time"] == "+1990-05-00T00:00:00Z"
    assert result["value"]["precision"] == 10
    assert result["precisionName"] == "month"


@needs_node
def test_year_only_uses_year_precision():
    result = from_parts({"year": "1990", "month": "", "day": ""})
    assert result["ok"] is True
    assert result["value"]["time"] == "+1990-00-00T00:00:00Z"
    assert result["value"]["precision"] == 9
    assert result["precisionName"] == "year"


@needs_node
def test_value_has_the_wikidata_time_fields():
    value = from_parts({"year": "1990"})["value"]
    assert value["timezone"] == 0
    assert value["before"] == 0
    assert value["after"] == 0
    assert value["calendarmodel"] == "http://www.wikidata.org/entity/Q1985727"


@needs_node
def test_leap_day_is_accepted():
    result = from_parts({"year": "2020", "month": "2", "day": "29"})
    assert result["ok"] is True
    assert result["value"]["time"] == "+2020-02-29T00:00:00Z"


@needs_node
def test_summary_explains_the_saved_precision():
    year = from_parts({"year": "1990"})["summary"]
    month = from_parts({"year": "1990", "month": "5"})["summary"]
    day = from_parts({"year": "1990", "month": "5", "day": "17"})["summary"]
    assert "year precision" in year
    assert "month precision" in month
    assert "day precision" in day


# ================= REJECTED INPUT =================

@needs_node
@pytest.mark.parametrize("parts, code", [
    ({}, "year-required"),
    ({"year": "   "}, "year-required"),
    ({"year": "90"}, "year-invalid"),
    ({"year": "abcd"}, "year-invalid"),
    ({"year": "1500"}, "year-range"),
    ({"year": "2027"}, "future-date"),
    ({"year": "1990", "month": "", "day": "5"}, "day-without-month"),
    ({"year": "1990", "month": "13"}, "month-invalid"),
    ({"year": "1990", "month": "0"}, "month-invalid"),
    ({"year": "1990", "month": "2", "day": "31"}, "day-invalid"),
    ({"year": "1990", "month": "4", "day": "31"}, "day-invalid"),
    ({"year": "1990", "month": "5", "day": "0"}, "day-invalid"),
    ({"year": "1990", "month": "5", "day": "x"}, "day-invalid"),
    ({"year": "2019", "month": "2", "day": "29"}, "day-invalid"),
    ({"year": "2026", "month": "12", "day": "18"}, "future-date"),
])
def test_invalid_input_is_rejected(parts, code):
    result = from_parts(parts)
    assert result["ok"] is False
    assert result["code"] == code
    assert result["message"]


# ================= WIRING =================

def test_page_loads_the_time_helper_before_the_editor():
    html = INDEX.read_text(encoding="utf-8")
    helper = html.find("/static/wikidata-time.js")
    editor = html.find("/static/task-editor.js")
    assert helper != -1, "index.html should load wikidata-time.js"
    assert editor != -1
    assert helper < editor


def test_missing_birthdate_uses_the_date_field():
    source = EDITOR.read_text(encoding="utf-8")
    start = source.index("missing_birthdate: {")
    end = source.index("missing_genre: {")
    block = source[start:end]
    assert 'type: "date"' in block
    assert "birthdate" in block
