"""Finder, task cards, pagination and notices fit 320-768px viewports."""
import json
import os
from pathlib import Path

import pytest

sync_api = pytest.importorskip(
    "playwright.sync_api",
    reason="Playwright is required for responsive layout tests.",
)

ROOT = Path(__file__).resolve().parent.parent
ORIGIN = "http://scout.test"
LONG_URL = "https://www.example.org/a/very/long/path/without/any/breaks/at/all"
TASKS = [
    {
        "qid": f"Q10{index}",
        "label": (
            "Supercalifragilisticexpialidocious-Internationalisation-Laboratorium"
            if index == 0 else f"Sample person {index}"
        ),
        "taskType": "missing_birthdate",
        "property": "Date of birth (P569)",
        "difficulty": "beginner",
        "country": "Nigeria",
        "topic": "musicians",
        "action": f"Add the missing value with a reliable reference {LONG_URL}",
        "hint": f"Check {LONG_URL}/for/sources",
        "wikidataUrl": f"https://www.wikidata.org/wiki/Q10{index}",
        "fetchedAt": "2026-12-01T00:00:00Z",
    }
    for index in range(3)
]
RESULTS = {"tasks": TASKS, "total": 30, "nextCursor": "next", "paging": {"nextCursor": "next"}}


def _launch(playwright):
    errors = []
    for options in ({}, {"channel": "chrome"}, {"channel": "msedge"}):
        try:
            return playwright.chromium.launch(headless=True, **options)
        except Exception as exc:  # pragma: no cover - depends on local browsers
            errors.append(str(exc))
    pytest.skip("No Chromium-based browser available: " + " | ".join(errors))


@pytest.fixture(scope="module")
def finder_html(tmp_path_factory):
    os.environ.setdefault("SECRET_KEY", "responsive-layout-test")
    os.environ["SCOUT_DB_PATH"] = str(
        tmp_path_factory.mktemp("responsive") / "tasks.db"
    )
    from app import app

    response = app.test_client().get("/?login=failed")
    assert response.status_code == 200
    return response.get_data(as_text=True)


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as playwright:
        browser = _launch(playwright)
        yield browser
        browser.close()


def _serve(finder_html):
    def handle(route):
        path = route.request.url[len(ORIGIN):].split("?")[0]
        if path.startswith("/static/"):
            file = ROOT / path.lstrip("/")
            types = {".css": "text/css", ".js": "application/javascript"}
            route.fulfill(
                status=200 if file.is_file() else 404,
                content_type=types.get(file.suffix, "application/octet-stream")
                + "; charset=utf-8",
                body=file.read_bytes() if file.is_file() else b"",
            )
        elif path.startswith("/api/tasks/") and "?" in route.request.url:
            route.fulfill(status=200, content_type="application/json",
                          body=json.dumps(RESULTS))
        elif path.startswith("/api/"):
            route.fulfill(status=200, content_type="application/json", body="[]")
        else:
            route.fulfill(status=200, content_type="text/html; charset=utf-8",
                          body=finder_html)
    return handle


@pytest.mark.parametrize("width", [320, 480, 768])
def test_finder_has_no_horizontal_scroll(browser, finder_html, width):
    page = browser.new_page(viewport={"width": width, "height": 900})
    try:
        page.route(f"{ORIGIN}/**", _serve(finder_html))
        page.goto(f"{ORIGIN}/?login=failed")
        page.click("#findBtn")
        page.wait_for_selector("#taskList > li")
        assert page.is_visible(".notice")
        assert page.is_visible("#pagination")
        sizes = page.evaluate(
            "() => [document.documentElement.scrollWidth, "
            "document.documentElement.clientWidth]"
        )
        assert sizes[0] <= sizes[1], f"horizontal scroll at {width}px: {sizes}"
        for selector in ("#taskForm", ".notice", "#taskList > li", "#pagination"):
            right = page.evaluate(
                "s => Math.max(...[...document.querySelectorAll(s)]"
                ".map(e => e.getBoundingClientRect().right))",
                selector,
            )
            assert right <= width, f"{selector} overflows at {width}px"
    finally:
        page.close()


@pytest.mark.parametrize(("width", "columns"), [(320, 1), (480, 1), (768, 2)])
def test_finder_grid_columns(browser, finder_html, width, columns):
    page = browser.new_page(viewport={"width": width, "height": 900})
    try:
        page.route(f"{ORIGIN}/**", _serve(finder_html))
        page.goto(f"{ORIGIN}/")
        tracks = page.evaluate(
            "() => getComputedStyle(document.getElementById('taskForm'))"
            ".gridTemplateColumns.split(' ').length"
        )
        assert tracks == columns
    finally:
        page.close()
