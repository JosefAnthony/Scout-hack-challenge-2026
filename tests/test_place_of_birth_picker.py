import json
from pathlib import Path

import pytest

sync_api = pytest.importorskip(
    "playwright.sync_api",
    reason="Playwright is required for place of birth picker tests.",
)

STATIC = Path(__file__).resolve().parent.parent / "static"

SEARCH_RESULTS = {
    "search": [
        {
            "id": "Q84",
            "label": "London",
            "description": "capital and largest city of the United Kingdom",
        },
        {
            "id": "Q92561",
            "label": "London",
            "description": "city in Ontario, Canada",
        },
    ]
}

TASK = {
    "qid": "Q42",
    "label": "Douglas Adams",
    "taskType": "missing_place_of_birth",
    "action": "Add place of birth",
}


def _launch(playwright):
    errors = []
    for options in ({}, {"channel": "chrome"}, {"channel": "msedge"}):
        try:
            return playwright.chromium.launch(headless=True, **options)
        except Exception as exc:  # pragma: no cover - depends on local browsers
            errors.append(str(exc))
    pytest.skip("No Chromium-based browser available: " + " | ".join(errors))


@pytest.fixture()
def page():
    with sync_api.sync_playwright() as playwright:
        browser = _launch(playwright)
        page = browser.new_page()
        page.route(
            "https://www.wikidata.org/w/api.php?**",
            lambda route: route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps(SEARCH_RESULTS),
            ),
        )
        page.set_content(
            "<!doctype html><html lang='en'><body>"
            "<div data-host></div>"
            "</body></html>"
        )
        for name in ("task-editor.js", "entity-autocomplete.js"):
            page.add_script_tag(
                content=(STATIC / name).read_text(encoding="utf-8")
            )
        page.evaluate("ScoutEntityAutocomplete.debounceMs = 0")
        yield page
        browser.close()


def _fields(page):
    return page.evaluate(
        "task => ScoutTaskEditor.getTaskTypeEditor(task.taskType).form.fields"
        ".map(f => ({name: f.name, type: f.type, required: !!f.required,"
        " help: f.help || ''}))",
        TASK,
    )


def _render_field(page):
    page.evaluate(
        """task => {
            document.querySelector("[data-host]").innerHTML =
                ScoutTaskEditor.renderFormScaffold(task, "ed");
        }""",
        TASK,
    )


def _search(page, text):
    page.fill("[data-entity-autocomplete-search]", text)
    page.wait_for_selector("[data-entity-autocomplete-list] [role=option]")


def test_place_of_birth_registration_uses_entity_field(page):
    fields = _fields(page)
    assert fields[0]["name"] == "placeOfBirth"
    assert fields[0]["type"] == "entity"
    assert fields[0]["required"] is True
    assert "city, town or village" in fields[0]["help"]
    assert [f["name"] for f in fields[1:]] == ["label", "action", "hint"]


def test_search_url_queries_wikidata_items(page):
    url = page.evaluate("ScoutEntityAutocomplete.searchUrl('Paris', 'en')")
    assert url.startswith("https://www.wikidata.org/w/api.php?")
    for part in ("action=wbsearchentities", "type=item", "search=Paris",
                 "origin=*", "language=en"):
        assert part in url


def test_suggestions_show_label_description_and_qid(page):
    _render_field(page)
    _search(page, "London")
    options = page.locator("[data-entity-autocomplete-list] [role=option]")
    assert options.count() == 2
    first = options.nth(0).inner_text()
    assert "London" in first
    assert "Q84" in first
    assert "capital and largest city of the United Kingdom" in first
    assert page.get_attribute(
        "[data-entity-autocomplete-search]", "aria-expanded"
    ) == "true"


def test_selecting_a_place_shows_qid_and_label(page):
    _render_field(page)
    _search(page, "London")
    page.click("[data-entity-id=Q92561]")
    assert page.input_value("input[name=placeOfBirth]") == "Q92561"
    assert page.input_value("input[name=placeOfBirthLabel]") == "London"
    assert page.is_visible("[data-entity-autocomplete-selected]")
    assert page.inner_text("[data-entity-autocomplete-selected-qid]") == "Q92561"
    assert page.inner_text("[data-entity-autocomplete-selected-label]") == "London"
    assert page.is_hidden("[data-entity-autocomplete-list]")


def test_keyboard_selection(page):
    _render_field(page)
    _search(page, "London")
    page.press("[data-entity-autocomplete-search]", "ArrowDown")
    page.press("[data-entity-autocomplete-search]", "ArrowDown")
    page.press("[data-entity-autocomplete-search]", "Enter")
    assert page.input_value("input[name=placeOfBirth]") == "Q92561"


def test_replace_clears_selection_for_a_new_search(page):
    _render_field(page)
    _search(page, "London")
    page.click("[data-entity-id=Q84]")
    page.click("[data-entity-autocomplete-replace]")
    assert page.input_value("input[name=placeOfBirth]") == ""
    assert page.is_hidden("[data-entity-autocomplete-selected]")
    _search(page, "London")
    page.click("[data-entity-id=Q92561]")
    assert page.input_value("input[name=placeOfBirth]") == "Q92561"


def test_typed_text_without_selection_is_not_submitted(page):
    _render_field(page)
    page.fill("[data-entity-autocomplete-search]", "Somewhere")
    values = page.evaluate(
        "ScoutTaskEditor.readEditorValues("
        "document.querySelector('[data-task-editor-form]'))"
    )
    assert values["placeOfBirth"] == ""
    assert values["placeOfBirthLabel"] == ""
    assert "Somewhere" not in values.values()


def test_payload_includes_selected_place(page):
    payload = page.evaluate(
        """task => ScoutTaskEditor.getTaskTypeEditor(task.taskType).buildPayload(
            task, {placeOfBirth: "Q84", placeOfBirthLabel: "London",
                   label: "Douglas Adams", action: "Add place", hint: ""})""",
        TASK,
    )
    assert payload["taskType"] == "missing_place_of_birth"
    assert payload["placeOfBirth"] == "Q84"
    assert payload["placeOfBirthLabel"] == "London"
