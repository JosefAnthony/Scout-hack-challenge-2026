
import re

import pytest
from playwright.sync_api import sync_playwright


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        yield browser
        browser.close()


@pytest.fixture
def page(browser, temp_db):
    import app as flask_app

    flask_app.app.config["TESTING"] = True

    with flask_app.app.test_client() as client:
        response = client.get("/")
        assert response.status_code == 200
        html = response.get_data(as_text=True)

    # The label helper is tested separately. Stub it here so the
    # homepage's inline JavaScript can run without loading external files.
    html = re.sub(
        r'<script src="/static/task-labels\.js[^>]*></script>',
        "",
        html,
    )

    page = browser.new_page()
    page.add_init_script("""
        window.ScoutLabels = {
            language: () => "en",
            titleAttributes: () => "",
            fallbackBadge: () => ""
        };
    """)
    page.set_content(html)
    yield page
    page.close()


def add_sample_task(page):
    page.evaluate("""
        () => {
            currentTasks = [{
                qid: "Q42",
                label: "Test Person",
                country: "Nigeria",
                topic: "musicians",
                taskType: "missing_birthdate",
                property: "Date of Birth (P569)",
                difficulty: "beginner",
                action: "Add a valid birth date",
                hint: "Check reliable sources",
                wikidataUrl: "https://www.wikidata.org/wiki/Q42",
                fetchedAt: null
            }];

            paging.total = 1;
            paging.nextCursor = null;
            paging.discovering = false;
            paging.sampled = false;
            cursorHistory = [null];

            renderTasks();
        }
    """)


def test_finder_controls_have_associated_labels(page):
    for control_id in ("country", "topic", "type"):
        label = page.locator(f'label[for="{control_id}"]')

        assert label.count() == 1
        assert label.inner_text().strip()
        assert page.locator(f"#{control_id}").count() == 1


def test_loading_and_pagination_have_status_regions(page):
    loading = page.locator("#loadingState")
    page_status = page.locator("#pageStatus")

    assert loading.get_attribute("role") == "status"
    assert loading.get_attribute("aria-live") == "polite"
    assert page_status.get_attribute("aria-live") == "polite"


def test_task_links_have_accessible_names(page):
    add_sample_task(page)

    title_link = page.get_by_role(
        "link", name="Test Person", exact=True
    )
    wikidata_link = page.get_by_role(
        "link", name="Open in Wikidata ↗", exact=True
    )

    assert title_link.count() == 1
    assert wikidata_link.count() == 1

def test_task_results_are_reachable_with_keyboard(page):
    add_sample_task(page)

    title_link = page.locator(".task-title")
    assert title_link.count() == 1

    page.locator("#findBtn").focus()

    reached_result = False

    for _ in range(20):
        page.keyboard.press("Tab")

        if title_link.evaluate(
            "(element) => element === document.activeElement"
        ):
            reached_result = True
            break

    assert reached_result, (
        "Task result link should be reachable using Tab"
    )
    # Start at the search button and use Tab to reach the results.
    page.locator("#findBtn").focus()
    page.keyboard.press("Tab")
    page.keyboard.press("Tab")

    focused = page.locator(".task-title").evaluate(
        "(element) => element === document.activeElement"
    )

    assert focused, "Task result link should be reachable using Tab"
  
