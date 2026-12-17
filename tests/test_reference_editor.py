import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "static" / "reference-editor.js"
TASK_EDITOR = ROOT / "static" / "task-editor.js"
INDEX = ROOT / "templates" / "index.html"
NODE = shutil.which("node")

needs_node = pytest.mark.skipif(NODE is None, reason="Node is not installed")

NOW = "2026-12-17T12:00:00Z"


def from_parts(parts, required=False):
    code = (
        "const api = require(process.argv[1]);"
        "const input = JSON.parse(process.argv[2]);"
        "const options = {required: input.required, now: new Date(input.now)};"
        "console.log(JSON.stringify(api.fromParts(input.parts, options)));"
    )
    payload = json.dumps({"parts": parts, "required": required, "now": NOW})
    result = subprocess.run(
        [NODE, "-e", code, str(SCRIPT), payload],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    return json.loads(result.stdout)


@needs_node
def test_valid_reference_with_all_parts():
    result = from_parts(
        {"url": "https://example.org/page", "title": "A page", "date": "2026-12-17"}
    )
    assert result["ok"] is True
    assert result["value"] == {
        "url": "https://example.org/page",
        "title": "A page",
        "retrieved": "2026-12-17",
    }


@needs_node
def test_url_only_leaves_title_and_date_empty():
    result = from_parts({"url": "https://example.org/page"})
    assert result["ok"] is True
    assert result["value"]["title"] is None
    assert result["value"]["retrieved"] is None


@needs_node
def test_empty_and_optional_gives_no_reference():
    result = from_parts({"url": "", "title": "", "date": ""})
    assert result["ok"] is True
    assert result["empty"] is True
    assert result["value"] is None


@needs_node
def test_empty_and_required_is_rejected():
    result = from_parts({"url": "", "title": "", "date": ""}, required=True)
    assert result["ok"] is False
    assert result["code"] == "url-required"
    assert result["field"] == "url"


@needs_node
def test_title_or_date_without_url_is_rejected():
    for parts in ({"title": "Only a title"}, {"date": "2026-01-01"}):
        result = from_parts(parts)
        assert result["ok"] is False
        assert result["code"] == "url-required"


@needs_node
@pytest.mark.parametrize(
    "url, code",
    [
        ("ftp://example.org/file", "url-scheme"),
        ("http://localhost/page", "url-invalid"),
        ("https://exa mple.org", "url-invalid"),
        ("not a link", "url-invalid"),
        ("https://example.org/" + "a" * 2100, "url-invalid"),
    ],
)
def test_bad_urls_are_rejected(url, code):
    result = from_parts({"url": url})
    assert result["ok"] is False
    assert result["code"] == code
    assert result["field"] == "url"


@needs_node
def test_title_over_limit_is_rejected():
    result = from_parts({"url": "https://example.org", "title": "a" * 401})
    assert result["ok"] is False
    assert result["code"] == "title-too-long"
    assert result["field"] == "title"


@needs_node
@pytest.mark.parametrize(
    "date, code",
    [
        ("17-12-2026", "date-invalid"),
        ("2026-02-30", "date-invalid"),
        ("1990-05-01", "date-range"),
        ("2026-12-18", "date-future"),
    ],
)
def test_bad_dates_are_rejected(date, code):
    result = from_parts({"url": "https://example.org", "date": date})
    assert result["ok"] is False
    assert result["code"] == code
    assert result["field"] == "date"


@needs_node
def test_today_is_accepted():
    result = from_parts({"url": "https://example.org", "date": "2026-12-17"})
    assert result["ok"] is True


def test_reference_script_loads_before_task_editor():
    html = INDEX.read_text(encoding="utf-8")
    reference = html.index("/static/reference-editor.js")
    editor = html.index("/static/task-editor.js")
    assert reference < editor


def test_reference_styles_are_linked():
    html = INDEX.read_text(encoding="utf-8")
    assert "/static/task-editor-reference.css" in html


def test_task_editor_handles_reference_field_type():
    source = TASK_EDITOR.read_text(encoding="utf-8")
    assert 'field.type === "reference"' in source
    assert "ScoutReferenceEditor" in source
