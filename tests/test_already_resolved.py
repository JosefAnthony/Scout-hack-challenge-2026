"""Already-resolved outcome: another contributor filled the gap first."""

import threading

import pytest
from werkzeug.serving import make_server

from database.db import get_connection
from services import task_edit_service
from services.cache_service import save_tasks
from tests.test_browser_smoke import _response_payload, _task_payload
from tests.test_dynamic_any_properties import make_task
from utils.wikidata_api import WikidataApiError

FILLED = {"Q1": {"claims": {"P569": [{"mainsnak": {}}]}, "descriptions": {}}}
EMPTY = {"Q1": {"claims": {}, "descriptions": {}}}


@pytest.fixture
def flask_app(temp_db):
    import app as app_module

    app_module.app.config["TESTING"] = True
    return app_module.app


@pytest.fixture
def client(flask_app):
    test_client = flask_app.test_client()
    with test_client.session_transaction() as session:
        session["inline_edit_csrf"] = "token"
    return test_client


def submit(client, task_type="missing_birthdate", changes=None):
    return client.post(
        "/api/tasks/edits",
        json={"qid": "Q1", "taskType": task_type, "changes": changes or {}},
        headers={"X-CSRF-Token": "token"},
    )


def resolved_at(qid, task_type):
    conn = get_connection()
    try:
        return conn.execute(
            "SELECT resolved_at FROM tasks WHERE qid = ? AND task_type = ?",
            (qid, task_type),
        ).fetchone()[0]
    finally:
        conn.close()


def test_filled_gap_is_reported_as_already_resolved(client, monkeypatch):
    monkeypatch.setattr(task_edit_service, "get_entities", lambda *a, **k: FILLED)
    save_tasks([make_task("Q1", "missing_birthdate")])

    response = submit(client)

    assert response.status_code == 200
    assert response.get_json() == {
        "status": "already_resolved",
        "code": "already_resolved",
        "qid": "Q1",
        "taskType": "missing_birthdate",
    }
    assert resolved_at("Q1", "missing_birthdate")


def test_description_gap_uses_the_submitted_language(client, monkeypatch):
    entity = {"Q1": {"claims": {}, "descriptions": {"en": {"value": "Singer"}}}}
    monkeypatch.setattr(task_edit_service, "get_entities", lambda *a, **k: entity)

    body = submit(client, "missing_description", {"language": "en"}).get_json()

    assert body["status"] == "already_resolved"


@pytest.mark.parametrize("lookup", [
    lambda *a, **k: EMPTY,
    lambda *a, **k: {},
    lambda *a, **k: (_ for _ in ()).throw(WikidataApiError("down")),
])
def test_open_unknown_or_unreachable_items_are_saved(client, monkeypatch, lookup):
    monkeypatch.setattr(task_edit_service, "get_entities", lookup)
    save_tasks([make_task("Q1", "missing_birthdate")])

    body = submit(client).get_json()

    assert body["status"] == "saved"
    assert resolved_at("Q1", "missing_birthdate") is None


# ---- browser ----

@pytest.fixture
def make_page(flask_app, monkeypatch):
    playwright_api = pytest.importorskip("playwright.sync_api")
    monkeypatch.setattr(
        task_edit_service, "get_entities", lambda *a, **k: {}
    )
    server = make_server("127.0.0.1", 0, flask_app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    playwright = playwright_api.sync_playwright().start()
    browser = playwright.chromium.launch()

    def open_page(pages, edit_response):
        page = browser.new_page()
        page.route("https://fonts.googleapis.com/**", lambda r: r.abort())
        page.route(
            "**/api/tasks/?*",
            lambda route: route.fulfill(
                json=pages[1 if "cursor=" in route.request.url else 0]
            ),
        )
        page.route(
            "**/api/tasks/edits",
            lambda route: route.fulfill(json=edit_response),
        )
        page.goto(f"http://127.0.0.1:{server.server_port}/")
        page.wait_for_function(
            "document.querySelector('#country').options.length > 0"
        )
        page.select_option("#type", "any")
        page.click("#findBtn")
        page.wait_for_selector("#taskList > li")
        page.evaluate("""() => {
            window.__events = [];
            const analytics = window.ScoutEditAnalytics;
            const record = analytics.recordEvent;
            analytics.recordEvent = (name, type) => {
                window.__events.push(name);
                return record(name, type);
            };
        }""")
        return page

    try:
        yield open_page
    finally:
        browser.close()
        playwright.stop()
        server.shutdown()
        thread.join(timeout=5)


def save_first_task(page):
    card = page.locator("#taskList > li").first
    card.locator("[data-task-edit]").click()
    page.wait_for_timeout(200)
    card.locator("[data-task-editor-form]").evaluate("f => f.requestSubmit()")
    return page.locator("[data-task-editor-status]")


RESOLVED = {"status": "already_resolved", "code": "already_resolved"}


def test_resolved_task_leaves_the_list_with_an_info_message(make_page):
    first, second = _task_payload("Q1"), _task_payload("Q2", label="Other")
    page = make_page([_response_payload([first, second])], RESOLVED)

    status = save_first_task(page)
    page.wait_for_function("document.querySelectorAll('#taskList > li').length === 1")

    assert status.inner_text() == "Someone else has already completed this task."
    assert "is-info" in status.get_attribute("class")
    assert "is-error" not in status.get_attribute("class")
    assert page.locator("#taskList > li").first.get_attribute("data-task-qid") == "Q2"
    assert page.inner_text("#taskCount") == "1 task"
    events = page.evaluate("window.__events")
    assert "editor_already_resolved" in events
    assert "editor_failed" not in events


def test_resolving_the_last_task_shows_the_empty_state(make_page):
    page = make_page([_response_payload([_task_payload("Q1")])], RESOLVED)

    save_first_task(page)
    page.wait_for_selector("#emptyState", state="visible")

    assert page.locator("#taskList > li").count() == 0
    assert page.is_hidden("#resultsBar")


def test_resolving_the_last_task_on_a_page_loads_the_next_batch(make_page):
    first = _response_payload([_task_payload("Q1")], total=2)
    first["nextCursor"] = 5
    second = _response_payload([_task_payload("Q2", label="Next")], total=1)

    page = make_page([first, second], RESOLVED)
    save_first_task(page)
    page.wait_for_function(
        "document.querySelector('#taskList > li')?.dataset.taskQid === 'Q2'"
    )

    assert page.locator("#taskList > li").count() == 1


def test_normal_save_keeps_the_task_and_counts_as_succeeded(make_page):
    page = make_page(
        [_response_payload([_task_payload("Q1"), _task_payload("Q2")])],
        {"status": "saved"},
    )

    status = save_first_task(page)
    page.wait_for_selector("[data-task-editor-status].is-success")

    assert "is-info" not in status.get_attribute("class")
    assert "editor_succeeded" in page.evaluate("window.__events")
    assert page.locator("#taskList > li").count() == 2
    assert "editor_already_resolved" not in page.evaluate("window.__events")


def test_server_error_is_shown_as_an_error_not_as_resolved(make_page):
    page = make_page(
        [_response_payload([_task_payload("Q1")])],
        {"error": "boom", "code": "invalid_csrf"},
    )

    status = save_first_task(page)
    page.wait_for_selector("[data-task-editor-status].is-error")

    assert "is-error" in status.get_attribute("class")
    assert page.locator("#taskList > li").count() == 1
