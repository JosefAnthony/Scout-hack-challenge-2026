import json
from pathlib import Path

import pytest

sync_api = pytest.importorskip(
    "playwright.sync_api",
    reason="Playwright is required for edit request wrapper tests.",
)

STATIC = Path(__file__).resolve().parent.parent / "static"
ORIGIN = "http://scout.test"
TOKEN = "csrf-test-token"
PAGE = (
    "<!doctype html><html lang='en'><head>"
    f"<meta name='csrf-token' content='{TOKEN}'></head>"
    "<body><div data-host></div>"
    "<script src='/static/edit-request.js'></script>"
    "<script src='/static/edit-analytics.js'></script>"
    "<script src='/static/task-editor.js'></script>"
    "</body></html>"
)
EDIT = {"qid": "Q42", "taskType": "missing_birthdate", "changes": {"label": "A"}}


def _launch(playwright):
    errors = []
    for options in ({}, {"channel": "chrome"}, {"channel": "msedge"}):
        try:
            return playwright.chromium.launch(headless=True, **options)
        except Exception as exc:  # pragma: no cover - depends on local browsers
            errors.append(str(exc))
    pytest.skip("No Chromium-based browser available: " + " | ".join(errors))


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as playwright:
        browser = _launch(playwright)
        yield browser
        browser.close()


class EditServer:
    def __init__(self):
        self.requests = []
        self.status = 200
        self.body = json.dumps({"status": "saved"})
        self.abort = False


@pytest.fixture()
def page(browser):
    server = EditServer()
    page = browser.new_page()

    def handle(route):
        path = route.request.url[len(ORIGIN):]
        if path.startswith("/static/"):
            route.fulfill(
                status=200,
                content_type="application/javascript; charset=utf-8",
                body=(STATIC / path[len("/static/"):]).read_text(encoding="utf-8"),
            )
        elif path == "/api/tasks/edits":
            server.requests.append({
                "headers": route.request.headers,
                "body": route.request.post_data,
            })
            if server.abort:
                route.abort()
            else:
                route.fulfill(
                    status=server.status,
                    content_type="application/json",
                    body=server.body,
                )
        elif path.startswith("/api/"):
            route.fulfill(status=204, body="")
        else:
            route.fulfill(status=200, content_type="text/html", body=PAGE)

    page.route(f"{ORIGIN}/**", handle)
    page.goto(f"{ORIGIN}/")
    page.server = server
    yield page
    page.close()


def _submit(page, edit=EDIT):
    return page.evaluate("edit => ScoutEditRequest.submitEdit(edit)", edit)


def test_request_includes_csrf_header_and_json_body(page):
    result = _submit(page)
    assert result["ok"] is True
    assert result["kind"] == "saved"
    sent = page.server.requests[0]
    assert sent["headers"]["x-csrf-token"] == TOKEN
    assert sent["headers"]["content-type"] == "application/json"
    assert json.loads(sent["body"]) == EDIT


def test_serialization_is_centralized(page):
    body = page.evaluate(
        "() => ScoutEditRequest.serializeEditRequest("
        "{qid: 'Q1', taskType: 'missing_genre', changes: null, extra: 1})"
    )
    assert json.loads(body) == {
        "qid": "Q1", "taskType": "missing_genre", "changes": {}
    }


def test_structured_validation_errors_are_parsed(page):
    page.server.status = 400
    page.server.body = json.dumps({
        "error": "Invalid edit changes.",
        "fieldErrors": {"label": "Label is too long.", "hint": ["Too", "short."]},
    })
    result = _submit(page)
    assert result["ok"] is False
    assert result["kind"] == "validation"
    assert result["status"] == 400
    assert result["message"] == "Invalid edit changes."
    assert result["fieldErrors"] == {
        "label": "Label is too long.", "hint": "Too short."
    }


@pytest.mark.parametrize(
    ("status", "kind"),
    [(403, "forbidden"), (409, "conflict"), (500, "server"), (503, "server")],
)
def test_failed_responses_get_a_consistent_kind(page, status, kind):
    page.server.status = status
    page.server.body = "<html>oops</html>"
    result = _submit(page)
    assert result["ok"] is False
    assert result["kind"] == kind
    assert result["status"] == status
    assert result["message"]
    assert result["fieldErrors"] == {}


def test_network_failure_is_reported(page):
    page.server.abort = True
    result = _submit(page)
    assert result["ok"] is False
    assert result["kind"] == "network"
    assert result["message"].startswith("Could not reach Scout")


def test_parallel_submissions_share_one_request(page):
    results = page.evaluate(
        """edit => {
            const states = [];
            const options = {onStateChange: s => states.push(s)};
            const first = ScoutEditRequest.submitEdit(edit, options);
            const second = ScoutEditRequest.submitEdit(edit, options);
            const busy = ScoutEditRequest.isSubmitting(edit);
            return Promise.all([first, second]).then(r => ({
                same: first === second, busy, states,
                after: ScoutEditRequest.isSubmitting(edit), ok: r[1].ok
            }));
        }""",
        EDIT,
    )
    assert results == {
        "same": True, "busy": True, "states": ["submitting", "idle"],
        "after": False, "ok": True,
    }
    assert len(page.server.requests) == 1


def _mount_editor(page):
    page.evaluate(
        """() => {
            const task = {qid: "Q42", label: "Douglas Adams",
                          taskType: "missing_birthdate", action: "Add date"};
            const host = document.querySelector("[data-host]");
            host.innerHTML = ScoutTaskEditor.editorMarkup(task, {editorId: "ed"});
            const editor = document.getElementById("ed");
            editor.hidden = false;
            ScoutTaskEditor.setPrerequisiteState(editor, "ready");
            window.__task = task;
            window.__editor = editor;
        }"""
    )


def test_editor_form_submits_through_wrapper_and_blocks_repeat_saves(page):
    _mount_editor(page)
    outcome = page.evaluate(
        """() => {
            const first = ScoutTaskEditor.commitEditorForm(__editor, __task);
            const button = __editor.querySelector("[data-task-editor-submit]");
            const busy = {
                submitting: __editor.dataset.submitting,
                disabled: button.disabled,
                text: button.textContent
            };
            const second = ScoutTaskEditor.commitEditorForm(__editor, __task);
            return Promise.all([first, second]).then(r => ({
                results: r, busy,
                after: __editor.dataset.submitting,
                text: button.textContent
            }));
        }"""
    )
    assert outcome == {
        "results": [True, False],
        "busy": {"submitting": "true", "disabled": True, "text": "Saving\u2026"},
        "after": "false",
        "text": "Save changes",
    }
    assert len(page.server.requests) == 1
    assert page.server.requests[0]["headers"]["x-csrf-token"] == TOKEN


def test_editor_shows_server_errors_and_stays_open(page):
    page.server.status = 400
    page.server.body = json.dumps({
        "error": "Invalid edit changes.",
        "fieldErrors": {"label": "Label is too long."},
    })
    _mount_editor(page)
    saved = page.evaluate(
        "() => ScoutTaskEditor.commitEditorForm(__editor, __task)"
    )
    assert saved is False
    assert page.is_visible("#ed [data-task-editor-validation]")
    assert "Label is too long." in page.inner_text(
        "#ed [data-task-editor-validation]"
    )
    assert page.inner_text("#ed [data-field-error=label]") == "Label is too long."
    assert page.evaluate("() => __task.label") == "Douglas Adams"


def test_editor_shows_generic_message_for_server_errors(page):
    page.server.status = 500
    page.server.body = "{}"
    _mount_editor(page)
    saved = page.evaluate(
        "() => ScoutTaskEditor.commitEditorForm(__editor, __task)"
    )
    assert saved is False
    assert "Scout could not save this edit. Please try again." in page.inner_text(
        "#ed [data-task-editor-validation]"
    )
