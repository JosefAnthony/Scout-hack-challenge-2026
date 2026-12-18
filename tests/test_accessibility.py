import os
import threading

import pytest
from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        yield browser
        browser.close()


@pytest.fixture(scope="module")
def live_server_url(tmp_path_factory):
    db_path = tmp_path_factory.mktemp("accessibility") / "tasks.db"
    previous_db_path = os.environ.get("SCOUT_DB_PATH")
    os.environ["SCOUT_DB_PATH"] = str(db_path)

    import app as flask_app

    flask_app.app.config["TESTING"] = True
    server = make_server("127.0.0.1", 0, flask_app.app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()
        if previous_db_path is None:
            os.environ.pop("SCOUT_DB_PATH", None)
        else:
            os.environ["SCOUT_DB_PATH"] = previous_db_path


@pytest.fixture
def page(browser, live_server_url):
    page = browser.new_page()

    def route_request(route):
        url = route.request.url
        if url.startswith(live_server_url) or url.startswith(("data:", "about:")):
            route.continue_()
        else:
            route.abort()

    page.route("**/*", route_request)
    page.goto(live_server_url, wait_until="domcontentloaded")
    page.wait_for_function(
        "document.querySelectorAll('#country option').length > 1"
    )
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
            showResultsBar();
        }
    """)


@pytest.mark.parametrize(
    "control_id",
    ("country", "topic", "type", "difficulty", "sort"),
)
def test_finder_controls_have_associated_labels(page, control_id):
    label = page.locator(f'label[for="{control_id}"]')
    control = page.locator(f"#{control_id}")

    assert label.count() == 1
    assert label.inner_text().strip()
    assert control.count() == 1


def test_finder_controls_are_focusable(page):
    for selector in (
        "#country",
        "#topic",
        "#type",
        "#difficulty",
        "#sort",
        "#findBtn",
    ):
        control = page.locator(selector)
        control.focus()
        assert control.evaluate("(element) => element === document.activeElement")


def test_loading_and_pagination_have_status_regions(page):
    loading = page.locator("#loadingState")
    page_status = page.locator("#pageStatus")
    results = page.locator("#results")

    assert loading.get_attribute("role") == "status"
    assert loading.get_attribute("aria-live") == "polite"
    assert page_status.get_attribute("aria-live") == "polite"
    assert results.get_attribute("aria-live") == "polite"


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
    wikidata_link = page.locator(".task-open a")

    page.locator("#findBtn").focus()
    reached_title = False
    for _ in range(30):
        page.keyboard.press("Tab")
        if title_link.evaluate(
            "(element) => element === document.activeElement"
        ):
            reached_title = True
            break

    assert reached_title, "Task result link should be reachable using Tab"

    page.keyboard.press("Tab")
    assert wikidata_link.evaluate(
        "(element) => element === document.activeElement"
    ), "Wikidata link should follow the task title in the tab order"
