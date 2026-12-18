"""Localized inline-edit messages."""

import threading

import pytest
from werkzeug.serving import make_server

from services import i18n
from services.edit_error_codes import EDIT_ERROR_CODES, message_key

RAW = "RAW SERVER TEXT <b>traceback</b>"


@pytest.fixture
def flask_app(temp_db):
    import app as app_module

    app_module.app.config["TESTING"] = True
    return app_module.app


@pytest.mark.parametrize("code", EDIT_ERROR_CODES)
def test_every_error_code_has_an_english_message(code):
    assert i18n.MESSAGES["en"].get(message_key(code))


@pytest.mark.parametrize("overrides,payload,code", [
    ({}, {"qid": "bad"}, "invalid_qid"),
    ({}, {"taskType": "BAD"}, "invalid_task_type"),
    ({}, {"changes": []}, "invalid_changes"),
    ({"SCOUT_INLINE_EDITING_ENABLED": "0"}, {}, "editing_disabled"),
    ({"SCOUT_READ_ONLY": "1"}, {}, "read_only"),
])
def test_rejected_edits_return_a_code(flask_app, monkeypatch, overrides, payload, code):
    for name, value in overrides.items():
        monkeypatch.setenv(name, value)
    client = flask_app.test_client()
    with client.session_transaction() as session:
        session["inline_edit_csrf"] = "token"

    body = client.post(
        "/api/tasks/edits",
        json={"qid": "Q1", "taskType": "missing_genre", **payload},
        headers={"X-CSRF-Token": "token"},
    ).get_json()

    assert body["code"] == code


def test_missing_csrf_token_returns_a_code(flask_app):
    response = flask_app.test_client().post("/api/tasks/edits", json={})

    assert response.get_json()["code"] == "invalid_csrf"


def test_missing_translation_falls_back_to_english(monkeypatch):
    key = message_key("edit_conflict")
    monkeypatch.delitem(i18n.MESSAGES["fr"], key)

    messages = i18n.messages_with_prefix("scout-edit-", "fr")

    assert messages[key] == i18n.MESSAGES["en"][key]


@pytest.fixture
def page(flask_app):
    playwright_api = pytest.importorskip("playwright.sync_api")
    server = make_server("127.0.0.1", 0, flask_app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with playwright_api.sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            tab = browser.new_page()
            tab.route("https://fonts.googleapis.com/**", lambda route: route.abort())
            tab.goto(f"http://127.0.0.1:{server.server_port}/?uselang=fr")
            yield tab
            browser.close()
    finally:
        server.shutdown()
        thread.join(timeout=5)


def save_and_read_status(page, status, body):
    page.route(
        "**/api/tasks/edits",
        lambda route: route.fulfill(status=status, json=body),
    )
    page.evaluate("""() => {
        const trigger = document.createElement("button");
        const box = document.createElement("div");
        document.body.append(trigger, box);
        const editor = ScoutTaskEditor.mountSingle({
            task: {qid: "Q1", taskType: "missing_birthdate",
                   label: "Example", action: "Add it"},
            trigger, editorContainer: box, editorId: "test-editor"
        });
        editor.open();
        box.querySelector("form").requestSubmit();
    }""")
    # The save is shown at once; wait for the server's answer to replace it.
    region = page.locator(
        "[data-task-editor-status].is-success, "
        "[data-task-editor-status].is-info, "
        "[data-task-editor-status].is-error"
    )
    region.wait_for()
    return region.inner_text()


@pytest.mark.parametrize("code", EDIT_ERROR_CODES)
def test_error_codes_show_localized_text(page, code):
    text = save_and_read_status(page, 400, {"error": RAW, "code": code})

    # "already resolved" is an outcome with its own message, not an error.
    key = (
        "scout-edit-already-resolved" if code == "already_resolved"
        else message_key(code)
    )
    assert text == i18n.MESSAGES["fr"][key]


@pytest.mark.parametrize("body", [
    {"error": RAW},
    {"error": RAW, "code": "something_new"},
])
def test_unknown_errors_show_the_generic_message(page, body):
    text = save_and_read_status(page, 500, body)

    assert text == i18n.MESSAGES["fr"]["scout-edit-error-generic"]


def test_success_is_localized(page):
    text = save_and_read_status(page, 200, {"status": "saved"})

    assert text == i18n.MESSAGES["fr"]["scout-edit-saved-birthdate"].replace("$1", "Q1")


def test_missing_message_in_the_browser_uses_safe_fallback(page):
    page.evaluate("() => { window.ScoutEditMessages = {}; }")

    text = save_and_read_status(page, 400, {"error": RAW, "code": "edit_conflict"})

    assert text == "Something went wrong. Please try again."
