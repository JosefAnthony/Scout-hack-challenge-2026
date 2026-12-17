import json
from pathlib import Path

import pytest

sync_api = pytest.importorskip(
    "playwright.sync_api",
    reason="Playwright is required for genre picker tests.",
)

STATIC = Path(__file__).resolve().parent.parent / "static"

SEARCH_RESULTS = {
    "search": [
        {"id": "Q4689522", "label": "Afrobeats",
         "description": "West African popular music genre"},
        {"id": "Q11399", "label": "rock music", "description": "genre of popular music"},
    ]
}

TASK = {"qid": "Q701", "label": "Genre Task", "taskType": "missing_genre",
        "action": "Add the genre"}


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


@pytest.fixture()
def page(browser):
    page = browser.new_page()
    page.route(
        "https://www.wikidata.org/w/api.php?**",
        lambda route: route.fulfill(status=200, content_type="application/json",
                                    body=json.dumps(SEARCH_RESULTS)),
    )
    page.set_content("<!doctype html><html lang='en'><body><div data-host></div></body></html>")
    for name in ("task-editor.js", "entity-autocomplete.js"):
        page.add_script_tag(content=(STATIC / name).read_text(encoding="utf-8"))
    page.evaluate("ScoutEntityAutocomplete.debounceMs = 0")
    yield page
    page.close()


def _render(page, task=TASK):
    page.evaluate(
        """task => {
            window.__task = task;
            document.querySelector("[data-host]").innerHTML =
                ScoutTaskEditor.renderFormScaffold(task, "ed");
        }""",
        task,
    )


def _select(page, qid, text="rock"):
    page.fill("[data-entity-autocomplete-search]", text)
    page.wait_for_selector(f"[data-entity-id={qid}]")
    page.click(f"[data-entity-id={qid}]")


def test_genre_uses_the_shared_entity_field(page):
    field = page.evaluate(
        "() => ScoutTaskEditor.getTaskTypeEditor('missing_genre').form.fields[0]"
    )
    assert field["name"] == "genre"
    assert field["type"] == "entity"
    assert field["required"] is True
    _render(page)
    assert page.locator("[data-entity-autocomplete] input[name=genre]").count() == 1


def test_selected_qid_is_the_form_value_and_payload(page):
    _render(page)
    _select(page, "Q11399")
    values = page.evaluate(
        "() => ScoutTaskEditor.readEditorValues(document.querySelector('form'))"
    )
    assert values["genre"] == "Q11399"
    assert values["genreLabel"] == "rock music"
    payload = page.evaluate(
        "values => ScoutTaskEditor.getTaskTypeEditor('missing_genre')"
        ".buildPayload(__task, values)",
        values,
    )
    assert payload["genre"] == "Q11399"
    assert payload["genreLabel"] == "rock music"


@pytest.mark.parametrize("value", ["", "Afrobeats", "q11399", "Q0", "P136"])
def test_payload_rejects_values_that_are_not_item_qids(page, value):
    payload = page.evaluate(
        "([task, value]) => ScoutTaskEditor.getTaskTypeEditor('missing_genre')"
        ".buildPayload(task, {genre: value})",
        [TASK, value],
    )
    assert payload["genre"] is None
    assert payload["genreLabel"] is None


def test_saved_genre_label_is_shown_when_rendered(page):
    _render(page, {**TASK, "genre": "Q11399", "genreLabel": "rock music"})
    assert page.is_visible("[data-entity-autocomplete-selected]")
    assert page.inner_text("[data-entity-autocomplete-selected-label]") == "rock music"
    assert page.inner_text("[data-entity-autocomplete-selected-qid]") == "Q11399"


def test_discarding_changes_resets_the_selection_display(page):
    _render(page)
    _select(page, "Q11399")
    page.evaluate(
        """() => ScoutTaskEditor.syncEditorFields(
            {querySelector: s => document.querySelector(s)}, __task)"""
    )
    assert page.input_value("input[name=genre]") == ""
    assert page.is_hidden("[data-entity-autocomplete-selected]")


def test_selection_clears_field_error_on_search_box(page):
    _render(page)
    page.evaluate(
        """() => {
            const field = document.querySelector('[data-task-editor-field=genre]');
            field.classList.add('is-invalid');
            field.querySelector('[data-entity-autocomplete-search]')
                .setAttribute('aria-invalid', 'true');
            document.addEventListener('change', e =>
                ScoutTaskEditor.clearFieldError(e.target));
        }"""
    )
    _select(page, "Q4689522", "Afro")
    assert page.get_attribute(
        "[data-entity-autocomplete-search]", "aria-invalid"
    ) is None
