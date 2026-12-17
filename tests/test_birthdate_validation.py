from pathlib import Path

import pytest

sync_api = pytest.importorskip(
    "playwright.sync_api",
    reason="Playwright is required for birth-date validation tests.",
)

STATIC = Path(__file__).resolve().parent.parent / "static"
TODAY = "2026-12-17"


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


def _validate(page, value, precision):
    return page.evaluate(
        """([value, precision, today]) => {
            const [y, m, d] = today.split("-").map(Number);
            return ScoutTaskEditor.validateBirthdate(value, precision, new Date(y, m - 1, d));
        }""",
        [value, precision, TODAY],
    )


def _error(page, value, precision):
    return _validate(page, value, precision)["errors"].get("birthdate")


@pytest.mark.parametrize(
    ("value", "precision"),
    [
        ("2024-02-29", "day"),
        ("2000-02-29", "day"),
        ("1980-02-05", "day"),
        ("1980-02", "month"),
        ("1980-12", "month"),
        ("1980", "year"),
        (" 1980-02-05 ", "day"),
    ],
)
def test_valid_birthdates_pass(page, value, precision):
    assert _validate(page, value, precision) == {"valid": True, "errors": {}}


@pytest.mark.parametrize(
    "value", ["2023-02-29", "1900-02-29", "2021-04-31", "2021-13-01", "2021-00-10", "2021-01-00"]
)
def test_invalid_calendar_dates_and_leap_years_are_rejected(page, value):
    assert _error(page, value, "day") == "Enter a real calendar date."


@pytest.mark.parametrize("value", ["1980-13", "1980-00"])
def test_invalid_month_only_dates_are_rejected(page, value):
    assert _error(page, value, "month") == "Enter a real calendar date."


@pytest.mark.parametrize(
    ("value", "precision", "message"),
    [
        ("05/02/1980", "day", "Enter the date as YYYY-MM-DD for day precision."),
        ("1980-2-5", "day", "Enter the date as YYYY-MM-DD for day precision."),
        ("1980-02", "day", "Enter the date as YYYY-MM-DD for day precision."),
        ("1980-02-05", "month", "Enter the date as YYYY-MM for month precision."),
        ("1980-2", "month", "Enter the date as YYYY-MM for month precision."),
        ("1980-02", "year", "Enter the date as YYYY for year precision."),
        ("80", "year", "Enter the date as YYYY for year precision."),
        ("nineteen", "year", "Enter the date as YYYY for year precision."),
    ],
)
def test_wrong_format_for_precision_is_rejected(page, value, precision, message):
    assert _error(page, value, precision) == message


@pytest.mark.parametrize(
    ("value", "precision", "valid"),
    [
        ("2026-12-17", "day", True),
        ("2026-12-18", "day", False),
        ("2026-12", "month", True),
        ("2027-01", "month", False),
        ("2026", "year", True),
        ("2027", "year", False),
    ],
)
def test_future_boundary(page, value, precision, valid):
    result = _validate(page, value, precision)
    assert result["valid"] is valid
    if not valid:
        assert result["errors"]["birthdate"] == "Date of birth cannot be in the future."


@pytest.mark.parametrize(
    ("value", "precision", "valid"),
    [
        ("1000-01-01", "day", True),
        ("0999-12-31", "day", False),
        ("1000-01", "month", True),
        ("0999-12", "month", False),
        ("1000", "year", True),
        ("0999", "year", False),
        ("0001", "year", False),
    ],
)
def test_lower_year_boundary(page, value, precision, valid):
    assert page.evaluate("() => ScoutTaskEditor.MIN_BIRTH_YEAR") == 1000
    result = _validate(page, value, precision)
    assert result["valid"] is valid
    if not valid:
        assert result["errors"]["birthdate"] == (
            "Date of birth must be in the year 1000 or later."
        )


@pytest.mark.parametrize("precision", ["", "  ", "decade", "DAY", None])
def test_missing_or_invalid_precision_is_rejected(page, precision):
    result = _validate(page, "1980-02-05", precision)
    assert result["valid"] is False
    assert result["errors"]["birthdatePrecision"] == "Select day, month, or year precision."


def test_missing_date_is_rejected(page):
    assert _validate(page, "", "day") == {
        "valid": False,
        "errors": {"birthdate": "Enter a date of birth."},
    }


FORM_SETUP = """() => {
    const task = { qid: "Q42", label: "Example", taskType: "missing_birthdate",
                   action: "Add a birth date." };
    document.body.innerHTML = ScoutTaskEditor.editorMarkup(task);
    const editor = document.querySelector("[data-task-editor]");
    editor.hidden = false;
    ScoutTaskEditor.setPrerequisiteState(editor, "ready", false);
    window.__task = task;
    window.__editor = editor;
    window.__form = editor.querySelector("[data-task-editor-form]");
}"""


def test_birthdate_form_has_precision_and_date_inputs(page):
    page.evaluate(FORM_SETUP)
    result = page.evaluate(
        """() => {
            const form = window.__form;
            return {
                precisionOptions: Array.from(form.elements.birthdatePrecision.options).map(o => o.value),
                precisionRequired: form.elements.birthdatePrecision.required,
                dateRequired: form.elements.birthdate.required,
                commonFields: ["label", "action", "hint"].every(n => form.elements[n]),
            };
        }"""
    )
    assert result == {
        "precisionOptions": ["", "day", "month", "year"],
        "precisionRequired": True,
        "dateRequired": True,
        "commonFields": True,
    }


@pytest.mark.parametrize(
    ("precision", "value", "field", "message"),
    [
        ("day", "2023-02-29", "birthdate", "Enter a real calendar date."),
        ("day", "2999-01-01", "birthdate", "Date of birth cannot be in the future."),
        ("year", "0500", "birthdate", "Date of birth must be in the year 1000 or later."),
        ("", "1980-02-05", "birthdatePrecision", "Select day, month, or year precision."),
        ("day", "", "birthdate", "Enter a date of birth."),
    ],
)
def test_errors_appear_beside_the_relevant_input(page, precision, value, field, message):
    page.evaluate(FORM_SETUP)
    result = page.evaluate(
        """([precision, value, field]) => {
            const form = window.__form;
            form.elements.label.value = "Example";
            form.elements.action.value = "Add a birth date.";
            form.elements.birthdatePrecision.value = precision;
            form.elements.birthdate.value = value;
            const valid = ScoutTaskEditor.validateEditorForm(window.__editor, window.__task);
            const wrapper = window.__editor.querySelector(`[data-task-editor-field="${field}"]`);
            const error = wrapper.querySelector("[data-field-error]");
            return {
                valid,
                invalid: form.elements[field].getAttribute("aria-invalid"),
                error: error.textContent,
                errorVisible: !error.hidden,
                describedBy: form.elements[field].getAttribute("aria-describedby").includes(error.id),
            };
        }""",
        [precision, value, field],
    )
    assert result == {
        "valid": False,
        "invalid": "true",
        "error": message,
        "errorVisible": True,
        "describedBy": True,
    }


def test_valid_birthdate_submits_value_and_precision(page):
    page.evaluate(FORM_SETUP)
    result = page.evaluate(
        """() => {
            const form = window.__form;
            form.elements.label.value = "Example";
            form.elements.action.value = "Add a birth date.";
            form.elements.birthdatePrecision.value = "month";
            form.elements.birthdate.value = "1980-02";
            const valid = ScoutTaskEditor.validateEditorForm(window.__editor, window.__task);
            const values = ScoutTaskEditor.readEditorValues(form);
            const payload = ScoutTaskEditor.getTaskTypeEditor("missing_birthdate")
                .buildPayload(window.__task, values);
            return { valid, birthdate: payload.birthdate, precision: payload.birthdatePrecision };
        }"""
    )
    assert result == {"valid": True, "birthdate": "1980-02", "precision": "month"}
