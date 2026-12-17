from pathlib import Path

import pytest

sync_api = pytest.importorskip(
    "playwright.sync_api",
    reason="Playwright is required for reference editor tests.",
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
            content=(STATIC / "reference-editor.js").read_text(encoding="utf-8")
        )
        page.add_script_tag(
            content=(STATIC / "task-editor.js").read_text(encoding="utf-8")
        )
        yield page
        browser.close()


@pytest.mark.parametrize(
    "url",
    [
        "https://example.org/source",
        "http://example.org",
        "  https://www.wikidata.org/wiki/Q42  ",
    ],
)
def test_valid_source_urls_pass(page, url):
    assert page.evaluate(
        "url => ScoutReferenceEditor.validateSourceUrl(url)", url
    ) is None


@pytest.mark.parametrize(
    ("url", "message"),
    [
        ("", "Source URL is required."),
        ("   ", "Source URL is required."),
        ("not a url", "Enter a valid source URL"),
        ("example.org/page", "Enter a valid source URL"),
        ("ftp://example.org/file", "Enter a valid source URL"),
        ("javascript:alert(1)", "Enter a valid source URL"),
    ],
)
def test_invalid_source_urls_are_rejected(page, url, message):
    result = page.evaluate(
        "url => ScoutReferenceEditor.validateSourceUrl(url)", url
    )
    assert result.startswith(message)


@pytest.mark.parametrize("value", ["", "2024-02-29", "1999-12-31"])
def test_valid_or_empty_retrieval_dates_pass(page, value):
    assert page.evaluate(
        "value => ScoutReferenceEditor.validateRetrievalDate(value)", value
    ) is None


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ("2024/01/31", "Enter the retrieval date as YYYY-MM-DD."),
        ("31-01-2024", "Enter the retrieval date as YYYY-MM-DD."),
        ("yesterday", "Enter the retrieval date as YYYY-MM-DD."),
        ("2023-02-29", "Enter a real calendar date for the retrieval date."),
        ("2024-13-01", "Enter a real calendar date for the retrieval date."),
    ],
)
def test_invalid_retrieval_dates_are_rejected(page, value, message):
    assert page.evaluate(
        "value => ScoutReferenceEditor.validateRetrievalDate(value)", value
    ) == message


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        (
            {"referenceUrl": "https://example.org/a"},
            {"url": "https://example.org/a", "title": None, "retrieved": None},
        ),
        (
            {"referenceUrl": "https://example.org/a", "referenceTitle": " Biography "},
            {"url": "https://example.org/a", "title": "Biography", "retrieved": None},
        ),
        (
            {"referenceUrl": "https://example.org/a", "referenceRetrieved": "2026-12-01"},
            {"url": "https://example.org/a", "title": None, "retrieved": "2026-12-01"},
        ),
        (
            {
                "referenceUrl": " https://example.org/a ",
                "referenceTitle": "Biography",
                "referenceRetrieved": "2026-12-01",
            },
            {"url": "https://example.org/a", "title": "Biography", "retrieved": "2026-12-01"},
        ),
    ],
)
def test_reference_payload_for_supported_field_combinations(page, values, expected):
    assert page.evaluate(
        "values => ScoutReferenceEditor.buildReferencePayload(values)", values
    ) == expected


def test_reference_payload_rejects_invalid_values_with_field_errors(page):
    result = page.evaluate(
        """() => {
            try {
                ScoutReferenceEditor.buildReferencePayload({
                    referenceUrl: "nope",
                    referenceRetrieved: "2023-02-30"
                });
                return null;
            } catch (error) {
                return error.errors;
            }
        }"""
    )
    assert set(result) == {"referenceUrl", "referenceRetrieved"}
    assert page.evaluate(
        "() => ScoutReferenceEditor.validateReference({}).errors"
    ) == {"referenceUrl": "Source URL is required."}


def test_reference_fields_support_a_custom_prefix(page):
    names = page.evaluate(
        "() => ScoutReferenceEditor.referenceFields({ prefix: 'source' }).map(f => [f.name, f.type, f.required])"
    )
    assert names == [
        ["sourceUrl", "url", True],
        ["sourceTitle", "text", False],
        ["sourceRetrieved", "date", False],
    ]
    assert page.evaluate(
        """() => ScoutReferenceEditor.buildReferencePayload(
            { sourceUrl: "https://example.org", sourceRetrieved: "2026-01-02" },
            { prefix: "source" }
        )"""
    ) == {"url": "https://example.org", "title": None, "retrieved": "2026-01-02"}


def test_reference_editor_embeds_in_a_task_type_form(page):
    result = page.evaluate(
        """() => {
            ScoutTaskEditor.registerTaskTypeEditor("test_reference_embed", {
                label: "Test",
                form: {
                    fields: [
                        { name: "label", label: "Task label", type: "text", required: true },
                        ...ScoutReferenceEditor.referenceFields()
                    ]
                },
                buildPayload: (task, values) => ({
                    ...task,
                    reference: ScoutReferenceEditor.buildReferencePayload(values)
                }),
                successMessage: "Saved."
            });
            const task = { qid: "Q42", label: "Example", taskType: "test_reference_embed" };
            document.body.innerHTML = ScoutTaskEditor.editorMarkup(task);
            const editor = document.querySelector("[data-task-editor]");
            editor.hidden = false;
            editor.dataset.prerequisiteState = "ready";
            const form = editor.querySelector("[data-task-editor-form]");
            const types = ["referenceUrl", "referenceTitle", "referenceRetrieved"]
                .map(name => [name, form.elements[name].type, form.elements[name].required]);
            form.elements.label.value = "Example";
            form.elements.referenceUrl.value = "not a url";
            form.elements.referenceRetrieved.value = "";
            const invalid = ScoutTaskEditor.validateEditorForm(editor, task);
            const urlError = editor.querySelector('[data-field-error="referenceUrl"]').textContent;
            form.elements.referenceUrl.value = "https://example.org/source";
            const valid = ScoutTaskEditor.validateEditorForm(editor, task);
            const values = ScoutTaskEditor.readEditorValues(form);
            const payload = ScoutReferenceEditor.buildReferencePayload(values);
            return { types, invalid, urlError, valid, payload };
        }"""
    )
    assert result["types"] == [
        ["referenceUrl", "url", True],
        ["referenceTitle", "text", False],
        ["referenceRetrieved", "date", False],
    ]
    assert result["invalid"] is False
    assert result["urlError"].startswith("Enter a valid source URL")
    assert result["valid"] is True
    assert result["payload"] == {
        "url": "https://example.org/source",
        "title": None,
        "retrieved": None,
    }
