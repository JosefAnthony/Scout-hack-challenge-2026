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


MIXED_P27_ENTITY = {
    "id": "Q42",
    "claims": {
        "P27": [
            {"id": "Q42$a", "mainsnak": {"datavalue": {"value": {"id": "Q1033"}}}, "references": []},
            {"id": "Q42$b", "mainsnak": {"datavalue": {"value": {"id": "Q145"}}},
             "references": [{"hash": "abc", "snaks": {}}]},
            {"id": "Q42$c", "mainsnak": {"datavalue": {"value": {"id": "Q30"}}}},
        ]
    },
}

MISSING_REFERENCE_SETUP = """entity => {
    const task = { qid: "Q42", label: "Example", taskType: "missing_reference",
                   action: "Add a source." };
    document.body.innerHTML = ScoutTaskEditor.editorMarkup(task);
    const editor = document.querySelector("[data-task-editor]");
    editor.hidden = false;
    ScoutTaskEditor.setPrerequisiteState(editor, "ready", true);
    ScoutTaskEditor.populateStatementSelect(editor, task, entity);
    window.__task = task;
    window.__editor = editor;
    window.__form = editor.querySelector("[data-task-editor-form]");
}"""


def test_missing_reference_lists_only_unreferenced_p27_statements_with_values(page):
    page.evaluate(MISSING_REFERENCE_SETUP, MIXED_P27_ENTITY)
    result = page.evaluate(
        """() => {
            const select = window.__form.elements.statement;
            return {
                multiple: select.multiple,
                options: Array.from(select.options).map(o => [o.value, o.textContent, o.selected]),
            };
        }"""
    )
    assert result["multiple"] is True
    assert result["options"] == [
        ["Q42$a", "Q42$a — Q1033", False],
        ["Q42$c", "Q42$c — Q30", False],
    ]


def test_missing_reference_requires_at_least_one_statement(page):
    page.evaluate(MISSING_REFERENCE_SETUP, MIXED_P27_ENTITY)
    result = page.evaluate(
        """() => {
            const form = window.__form;
            form.elements.label.value = "Example";
            form.elements.action.value = "Add a source.";
            form.elements.referenceUrl.value = "https://example.org/source";
            const valid = ScoutTaskEditor.validateEditorForm(window.__editor, window.__task);
            const error = window.__editor.querySelector('[data-field-error="statement"]').textContent;
            return { valid, error };
        }"""
    )
    assert result == {"valid": False, "error": "Select a statement to reference."}


def test_missing_reference_preserves_selected_ids_for_reference_payload(page):
    page.evaluate(MISSING_REFERENCE_SETUP, MIXED_P27_ENTITY)
    result = page.evaluate(
        """() => {
            const form = window.__form;
            form.elements.label.value = "Example";
            form.elements.action.value = "Add a source.";
            form.elements.referenceUrl.value = "https://example.org/source";
            form.elements.referenceRetrieved.value = "2026-12-01";
            Array.from(form.elements.statement.options).forEach(o => { o.selected = true; });
            const valid = ScoutTaskEditor.validateEditorForm(window.__editor, window.__task);
            const values = ScoutTaskEditor.readEditorValues(form);
            const payload = ScoutTaskEditor.getTaskTypeEditor("missing_reference")
                .buildPayload(window.__task, values);
            return { valid, statement: values.statement, statementIds: payload.statementIds,
                     reference: payload.reference };
        }"""
    )
    assert result["valid"] is True
    assert result["statement"] == ["Q42$a", "Q42$c"]
    assert result["statementIds"] == ["Q42$a", "Q42$c"]
    assert result["reference"] == {
        "url": "https://example.org/source",
        "title": None,
        "retrieved": "2026-12-01",
        "statementIds": ["Q42$a", "Q42$c"],
    }


def test_missing_reference_keeps_previous_selection_and_single_default(page):
    page.evaluate(MISSING_REFERENCE_SETUP, MIXED_P27_ENTITY)
    kept = page.evaluate(
        """entity => {
            window.__task.statementIds = ["Q42$c"];
            ScoutTaskEditor.populateStatementSelect(window.__editor, window.__task, entity);
            return Array.from(window.__form.elements.statement.selectedOptions).map(o => o.value);
        }""",
        MIXED_P27_ENTITY,
    )
    assert kept == ["Q42$c"]
    single = page.evaluate(
        """() => {
            const entity = { claims: { P27: [
                { id: "Q42$only", mainsnak: { datavalue: { value: { id: "Q1033" } } }, references: [] }
            ] } };
            window.__task.statementIds = undefined;
            ScoutTaskEditor.populateStatementSelect(window.__editor, window.__task, entity);
            return Array.from(window.__form.elements.statement.selectedOptions).map(o => o.value);
        }"""
    )
    assert single == ["Q42$only"]


def test_missing_reference_with_no_unreferenced_statements(page):
    entity = {"claims": {"P27": [MIXED_P27_ENTITY["claims"]["P27"][1]]}}
    page.evaluate(MISSING_REFERENCE_SETUP, entity)
    result = page.evaluate(
        """() => {
            const select = window.__form.elements.statement;
            return [select.disabled, Array.from(select.options).map(o => o.textContent)];
        }"""
    )
    assert result == [True, ["No unreferenced statements available"]]


def test_missing_reference_statements_use_a_checkbox_dropdown(page):
    page.evaluate(MISSING_REFERENCE_SETUP, MIXED_P27_ENTITY)
    result = page.evaluate(
        """() => {
            const editor = window.__editor;
            const select = window.__form.elements.statement;
            const toggle = editor.querySelector("[data-task-editor-dropdown-toggle]");
            const menu = editor.querySelector("[data-task-editor-dropdown-menu]");
            const summary = () => editor.querySelector("[data-task-editor-dropdown-summary]").textContent;
            const out = { closedSummary: summary(), menuHiddenAtStart: menu.hidden };
            toggle.click();
            out.openAfterClick = !menu.hidden && toggle.getAttribute("aria-expanded") === "true";
            const boxes = Array.from(menu.querySelectorAll("input[type=checkbox]"));
            out.checkboxes = boxes.map(b => [b.value, b.nextElementSibling.textContent, b.checked]);
            boxes[0].click();
            out.afterOne = [summary(), Array.from(select.selectedOptions).map(o => o.value)];
            boxes[1].click();
            out.afterTwo = [summary(), Array.from(select.selectedOptions).map(o => o.value)];
            boxes[0].click();
            out.afterUncheck = Array.from(select.selectedOptions).map(o => o.value);
            boxes[1].dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
            out.closedByEscape = menu.hidden && document.activeElement === toggle;
            out.editorStillOpen = !editor.hidden;
            return out;
        }"""
    )
    assert result["closedSummary"] == "Select statements"
    assert result["menuHiddenAtStart"] is True
    assert result["openAfterClick"] is True
    assert result["checkboxes"] == [
        ["Q42$a", "Q42$a — Q1033", False],
        ["Q42$c", "Q42$c — Q30", False],
    ]
    assert result["afterOne"] == ["Q42$a — Q1033", ["Q42$a"]]
    assert result["afterTwo"] == ["2 statements selected", ["Q42$a", "Q42$c"]]
    assert result["afterUncheck"] == ["Q42$c"]
    assert result["closedByEscape"] is True
    assert result["editorStillOpen"] is True
