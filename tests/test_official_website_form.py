from pathlib import Path

import pytest

sync_api = pytest.importorskip(
    "playwright.sync_api",
    reason="Playwright is required for official website form tests.",
)

STATIC = Path(__file__).resolve().parent.parent / "static"


def _launch(playwright):
    errors = []
    for options in ({}, {"channel": "chrome"}, {"channel": "msedge"}):
        try:
            return playwright.chromium.launch(headless=True, **options)
        except Exception as exc:  # pragma: no cover - depends on local browsers
            errors.append(str(exc))
    pytest.skip("No Chromium-based browser available: " + " | ".join(errors))


@pytest.fixture(scope="module")
def page():
    with sync_api.sync_playwright() as playwright:
        browser = _launch(playwright)
        page = browser.new_page()
        page.set_content("<!doctype html><html><body></body></html>")
        page.add_script_tag(
            content=(STATIC / "task-editor.js").read_text(encoding="utf-8")
        )
        yield page
        browser.close()


def _normalize(page, value):
    return page.evaluate(
        "value => ScoutTaskEditor.normalizeOfficialWebsiteUrl(value)", value
    )


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("example.org", "https://example.org"),
        ("www.example.org/about", "https://www.example.org/about"),
        ("example.org:8080/home", "https://example.org:8080/home"),
        ("https://example.org", "https://example.org"),
        ("http://example.org/path?q=1", "http://example.org/path?q=1"),
        ("HTTPS://Example.org", "HTTPS://Example.org"),
        ("  https://example.org  ", "https://example.org"),
        ("example.org \t\n", "https://example.org"),
    ],
)
def test_accepted_urls_are_normalized(page, value, expected):
    assert _normalize(page, value) == {"url": expected, "error": None}


@pytest.mark.parametrize(
    "value",
    [
        "ftp://example.org",
        "mailto:info@example.org",
        "javascript:alert(1)",
        "file:///etc/passwd",
        "data:text/html,hi",
    ],
)
def test_unsupported_protocols_are_rejected(page, value):
    assert _normalize(page, value) == {
        "url": None,
        "error": "Only http:// and https:// website URLs are supported.",
    }


@pytest.mark.parametrize(
    "value", ["exa mple.org", "https://", "http://exa mple.org", "https:// example.org"]
)
def test_invalid_urls_are_rejected(page, value):
    assert _normalize(page, value) == {
        "url": None,
        "error": "Enter a valid website URL, for example https://example.org.",
    }


@pytest.mark.parametrize("value", ["", "   "])
def test_empty_url_is_rejected(page, value):
    assert _normalize(page, value) == {
        "url": None,
        "error": "Enter the official website URL.",
    }


FORM_SETUP = """() => {
    const task = { qid: "Q42", label: "Example", taskType: "missing_official_website",
                   action: "Add the official website." };
    document.body.innerHTML = ScoutTaskEditor.editorMarkup(task);
    const editor = document.querySelector("[data-task-editor]");
    editor.hidden = false;
    ScoutTaskEditor.setPrerequisiteState(editor, "ready", false);
    window.__task = task;
    window.__editor = editor;
    window.__form = editor.querySelector("[data-task-editor-form]");
}"""


def test_official_website_form_uses_shared_scaffold_with_url_field(page):
    page.evaluate(FORM_SETUP)
    result = page.evaluate(
        """() => {
            const input = window.__form.elements.website;
            const field = input.closest("[data-task-editor-field]");
            return {
                type: input.type,
                required: input.required,
                label: field.querySelector("label").textContent,
                hasError: Boolean(field.querySelector('[data-field-error="website"][role="alert"]')),
                describedBy: input.getAttribute("aria-describedby"),
                otherFields: ["label", "action", "hint"].every(n => window.__form.elements[n]),
            };
        }"""
    )
    assert result["type"] == "url"
    assert result["required"] is True
    assert result["label"].startswith("Official website URL")
    assert result["hasError"] is True
    assert "editor" in result["describedBy"] and result["describedBy"].endswith("website-error")
    assert result["otherFields"] is True


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ("", "Enter the official website URL."),
        ("ftp://example.org", "Only http:// and https:// website URLs are supported."),
        ("exa mple.org", "Enter a valid website URL, for example https://example.org."),
    ],
)
def test_invalid_website_shows_accessible_validation_message(page, value, message):
    page.evaluate(FORM_SETUP)
    result = page.evaluate(
        """value => {
            const form = window.__form;
            form.elements.label.value = "Example";
            form.elements.action.value = "Add the official website.";
            form.elements.website.value = value;
            const valid = ScoutTaskEditor.validateEditorForm(window.__editor, window.__task);
            const input = form.elements.website;
            const error = window.__editor.querySelector('[data-field-error="website"]');
            return {
                valid,
                invalid: input.getAttribute("aria-invalid"),
                error: error.textContent,
                errorHidden: error.hidden,
                summary: window.__editor.querySelector("[data-task-editor-validation]").textContent,
            };
        }""",
        value,
    )
    assert result["valid"] is False
    assert result["invalid"] == "true"
    assert result["error"] == message
    assert result["errorHidden"] is False
    assert message in result["summary"]


def test_valid_website_builds_normalized_payload(page):
    page.evaluate(FORM_SETUP)
    result = page.evaluate(
        """() => {
            const form = window.__form;
            form.elements.label.value = "Example";
            form.elements.action.value = "Add the official website.";
            form.elements.website.value = "  example.org/about  ";
            const valid = ScoutTaskEditor.validateEditorForm(window.__editor, window.__task);
            const values = ScoutTaskEditor.readEditorValues(form);
            const payload = ScoutTaskEditor.getTaskTypeEditor("missing_official_website")
                .buildPayload(window.__task, values);
            return { valid, website: payload.website, taskType: payload.taskType,
                     submitted: values.website };
        }"""
    )
    assert result == {
        "valid": True,
        "website": "https://example.org/about",
        "taskType": "missing_official_website",
        "submitted": "https://example.org/about",
    }
