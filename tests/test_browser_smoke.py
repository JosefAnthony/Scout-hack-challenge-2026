"""Browser end-to-end smoke test for the task finder.

Requires the Playwright Python package from ``requirements-dev.txt`` and a
Chromium-compatible browser. Install the managed browser once with::

    python -m playwright install chromium

If the managed browser is not installed, the test tries an installed Google
Chrome or Microsoft Edge. When no browser is available it skips with the
installation instructions instead of failing.

The test launches the Flask application in a subprocess against a temporary
SQLite database. Browser requests to the finder API are fulfilled by an
in-test mock endpoint, so no live Wikidata or other network service is needed.
"""

import asyncio
import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

import pytest

playwright_api = pytest.importorskip(
    "playwright.async_api",
    reason=(
        "Install browser test dependencies with "
        "`pip install -r requirements-dev.txt`."
    ),
)

ROOT = Path(__file__).resolve().parent.parent
BROWSER_INSTALL_HINT = (
    "No Playwright-compatible browser is available. Install Chromium with "
    "`python -m playwright install chromium`, or install Google Chrome or "
    "Microsoft Edge, then rerun the browser smoke test."
)


class BrowserUnavailable(RuntimeError):
    """Raised when no browser can be launched for the smoke test."""


def _free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _wait_for_server(base_url, process, log_file, timeout_seconds=20):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.monotonic() + timeout_seconds
    last_error = None

    while time.monotonic() < deadline:
        if process.poll() is not None:
            log_file.flush()
            log_file.seek(0)
            output = log_file.read()
            pytest.fail(
                "Scout server exited during startup "
                f"(exit {process.returncode}).\n{output}"
            )
        try:
            with opener.open(base_url, timeout=1) as response:
                if response.status == 200:
                    return
        except Exception as exc:  # Server may still be binding/importing.
            last_error = exc
        time.sleep(0.1)

    pytest.fail(f"Scout server did not become ready at {base_url}: {last_error}")


@pytest.fixture(scope="module")
def live_server(tmp_path_factory):
    db_path = tmp_path_factory.mktemp("browser-smoke") / "tasks.db"
    port = _free_port()
    env = os.environ.copy()
    env.update({
        "SCOUT_DB_PATH": str(db_path),
        "SECRET_KEY": "browser-smoke-test-secret",
        "CAMPAIGN_MAINTAINERS": "",
    })
    startup = (
        "from app import app\n"
        f"app.run(host='127.0.0.1', port={port}, debug=False, "
        "use_reloader=False)\n"
    )
    log_path = tmp_path_factory.mktemp("browser-smoke-server") / "server.log"
    log_file = log_path.open("w+", encoding="utf-8")
    process = subprocess.Popen(
        [sys.executable, "-c", startup],
        cwd=str(ROOT),
        env=env,
        stdout=log_file,
        stderr=subprocess.STDOUT,
        text=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    base_url = f"http://127.0.0.1:{port}"
    try:
        _wait_for_server(base_url, process, log_file)
        yield base_url
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        log_file.close()


@pytest.fixture(scope="module")
def live_server_editing_disabled(tmp_path_factory):
    db_path = tmp_path_factory.mktemp("browser-disabled") / "tasks.db"
    port = _free_port()
    env = os.environ.copy()
    env.update({
        "SCOUT_DB_PATH": str(db_path),
        "SECRET_KEY": "browser-smoke-test-secret",
        "CAMPAIGN_MAINTAINERS": "",
        "SCOUT_INLINE_EDITING_ENABLED": "0",
    })
    startup = (
        "from app import app\n"
        f"app.run(host='127.0.0.1', port={port}, debug=False, "
        "use_reloader=False)\n"
    )
    log_path = (
        tmp_path_factory.mktemp("browser-disabled-server") / "server.log"
    )
    log_file = log_path.open("w+", encoding="utf-8")
    process = subprocess.Popen(
        [sys.executable, "-c", startup],
        cwd=str(ROOT),
        env=env,
        stdout=log_file,
        stderr=subprocess.STDOUT,
        text=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    base_url = f"http://127.0.0.1:{port}"
    try:
        _wait_for_server(base_url, process, log_file)
        yield base_url
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        log_file.close()


async def _launch_browser(playwright):
    attempts = (
        ("bundled Chromium", {}),
        ("Google Chrome", {"channel": "chrome"}),
        ("Microsoft Edge", {"channel": "msedge"}),
    )
    errors = []
    for label, options in attempts:
        try:
            return await playwright.chromium.launch(headless=True, **options)
        except Exception as exc:
            errors.append(f"{label}: {exc}")

    raise BrowserUnavailable(
        BROWSER_INSTALL_HINT + "\nLaunch attempts:\n" + "\n".join(errors)
    )


def _task_payload(
    qid="Q42",
    label="Example Musician",
    task_type="missing_birthdate",
    message="Missing date of birth",
    action="Find and add a valid birth date from a reliable source",
    property_label="Date of Birth (P569)",
    difficulty="beginner",
    hint="Use a reliable source.",
):
    return {
        "qid": qid,
        "label": label,
        "country": "Nigeria",
        "topic": "musicians",
        "taskType": task_type,
        "message": message,
        "action": action,
        "property": property_label,
        "wikidataUrl": f"https://www.wikidata.org/wiki/{qid}",
        "difficulty": difficulty,
        "hint": hint,
        "fetchedAt": None,
    }


def _response_payload(tasks, *, discovering=False, total=None):
    return {
        "tasks": tasks,
        "total": len(tasks) if total is None else total,
        "limit": 20,
        "cursor": None,
        "nextCursor": None,
        "capped": False,
        "sampled": False,
        "discovering": discovering,
    }


async def _success_flow(base_url):
    payload = _response_payload([_task_payload()])
    request_started = asyncio.Event()
    release_response = asyncio.Event()
    requests = []

    async def mock_finder(route):
        requests.append(route.request.url)
        request_started.set()
        await release_response.wait()
        await route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(payload),
        )

    async with playwright_api.async_playwright() as playwright:
        browser = await _launch_browser(playwright)
        try:
            page = await browser.new_page()
            page_errors = []
            page.on("pageerror", lambda error: page_errors.append(str(error)))
            await page.route(re.compile(r".*/api/tasks/\?.*"), mock_finder)

            response = await page.goto(base_url, wait_until="domcontentloaded")
            assert response is not None and response.status == 200
            await page.wait_for_function(
                "document.querySelector('#country').options.length > 0"
            )
            assert await page.input_value("#country") == "Q1033"
            assert await page.input_value("#topic") == "musicians"
            assert await page.input_value("#type") == "missing_birthdate"
            assert await page.is_visible("#finder")
            assert not await page.is_visible("#loadingState")

            await page.click("#findBtn")
            await page.wait_for_selector("#loadingState:not([hidden])")
            assert await page.get_attribute("#loadingState", "aria-busy") == "true"
            assert await page.inner_text("#loadingState p") == "Loading tasks…"
            assert await page.inner_text("#findBtn") == "Finding tasks"
            assert await page.is_disabled("#findBtn")

            await asyncio.wait_for(request_started.wait(), timeout=5)
            assert len(requests) == 1
            parsed = urllib.parse.urlparse(requests[0])
            assert parsed.path == "/api/tasks/"
            assert urllib.parse.parse_qs(parsed.query) == {
                "country": ["Q1033"],
                "topic": ["musicians"],
                "type": ["missing_birthdate"],
                "meta": ["1"],
                "limit": ["20"],
            }

            release_response.set()
            await page.wait_for_selector("#taskList li")
            await page.wait_for_selector("#loadingState", state="hidden")

            assert await page.is_visible("#resultsBar")
            assert await page.inner_text("#taskCount") == "1 task"
            assert await page.inner_text("#taskList li .task-title") == (
                "Example Musician"
            )
            detail_href = await page.get_attribute(
                "#taskList li .task-title", "href"
            )
            assert detail_href.startswith("/tasks/Q42/missing_birthdate?")
            assert "country=Nigeria" in detail_href
            assert "topic=musicians" in detail_href
            assert await page.inner_text(".task-missing") == (
                "Missing: Date of Birth (P569)"
            )
            assert "Find and add a valid birth date" in await page.inner_text(
                ".task-detail"
            )
            assert await page.inner_text(".task-hint") == (
                "Where to look: Use a reliable source."
            )
            assert await page.inner_text(".badge") == "Beginner"
            assert not await page.is_visible("#errorState")
            assert await page.inner_text("#findBtn") == "Find tasks"
            assert not await page.is_disabled("#findBtn")
            assert page_errors == []
        finally:
            await browser.close()


async def _wdqs_failure_fallback_flow(base_url):
    cached_payload = _response_payload(
        [_task_payload(
            qid="Q99",
            label="Cached Musician",
            message="Missing place of birth",
            action="Find and add the person's place of birth from a reliable source",
            property_label="Place of birth (P19)",
        )],
        discovering=True,
    )
    empty_payload = _response_payload([], discovering=True)
    responses = [cached_payload, empty_payload]

    async def mock_finder(route):
        await route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(responses.pop(0)),
        )

    async with playwright_api.async_playwright() as playwright:
        browser = await _launch_browser(playwright)
        try:
            page = await browser.new_page()
            page_errors = []
            page.on("pageerror", lambda error: page_errors.append(str(error)))
            await page.route(re.compile(r".*/api/tasks/\?.*"), mock_finder)
            await page.goto(base_url, wait_until="domcontentloaded")
            await page.wait_for_function(
                "document.querySelector('#country').options.length > 0"
            )

            await page.click("#findBtn")
            await page.wait_for_selector("#taskList li")
            assert await page.inner_text("#taskList li .task-title") == (
                "Cached Musician"
            )
            assert await page.inner_text(".task-missing") == (
                "Missing: Place of birth (P19)"
            )
            assert await page.is_visible("#resultsNote")
            assert await page.inner_text("#resultsNote") == (
                "Scout is discovering more tasks for these filters in the "
                "background. This page will update automatically."
            )
            assert not await page.is_visible("#errorState")

            await page.click("#findBtn")
            await page.wait_for_selector("#emptyState:not([hidden])")
            assert await page.inner_text("#emptyMessage") == (
                "Scout is discovering tasks for these filters — checking again "
                "shortly (1/10)."
            )
            assert not await page.is_visible("#errorState")
            assert await page.inner_text("#findBtn") == "Find tasks"
            assert page_errors == []
        finally:
            await browser.close()


def _run_browser_scenario(scenario, base_url):
    try:
        asyncio.run(scenario(base_url))
    except BrowserUnavailable as exc:
        pytest.skip(str(exc))


def test_browser_smoke_finder_submission_loading_and_success(live_server):
    _run_browser_scenario(_success_flow, live_server)


def test_browser_smoke_wdqs_failure_fallback(live_server):
    _run_browser_scenario(_wdqs_failure_fallback_flow, live_server)


def _editor_task_payload(index, qid, task_type):
    if task_type == "missing_place_of_birth":
        message = "Missing place of birth"
        action = f"Find place of birth {index}"
        property_label = "Place of birth (P19)"
    else:
        message = "Missing description"
        action = f"Write description {index}"
        property_label = "Description"
    return _task_payload(
        qid=qid,
        label=f"Editor Task {index}",
        task_type=task_type,
        message=message,
        action=action,
        property_label=property_label,
        difficulty="intermediate",
        hint=f"Use source {index}.",
    )


async def _inline_editor_context_flow(base_url):
    page_one_tasks = [
        _editor_task_payload(
            index,
            f"Q{100 + index}",
            "missing_place_of_birth" if index % 2 == 0 else "missing_description",
        )
        for index in range(1, 21)
    ]
    page_two_tasks = [
        _editor_task_payload(
            index,
            f"Q{200 + index}",
            "missing_place_of_birth" if index % 2 == 0 else "missing_description",
        )
        for index in range(1, 21)
    ]
    page_one = _response_payload(page_one_tasks, total=40)
    page_one["nextCursor"] = 20
    page_two = _response_payload(page_two_tasks, total=40)
    requests = []

    async def mock_finder(route):
        parsed = urllib.parse.urlparse(route.request.url)
        params = urllib.parse.parse_qs(parsed.query)
        requests.append(params)
        payload = page_two if params.get("cursor") == ["20"] else page_one
        await route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(payload),
        )

    async with playwright_api.async_playwright() as playwright:
        browser = await _launch_browser(playwright)
        try:
            page = await browser.new_page(viewport={"width": 1280, "height": 720})
            page_errors = []
            page.on("pageerror", lambda error: page_errors.append(str(error)))
            await page.route(re.compile(r".*/api/tasks/\?.*"), mock_finder)
            await page.goto(base_url, wait_until="domcontentloaded")
            await page.wait_for_function(
                "document.querySelector('#country').options.length > 0"
            )

            await page.select_option("#topic", "writers")
            await page.select_option("#type", "any")
            await page.select_option("#difficulty", "intermediate")
            await page.select_option("#sort", "title")
            await page.click("#findBtn")
            await page.wait_for_selector("#taskList > li")
            assert await page.locator("#taskList > li").count() == 20

            await page.click("#nextPageBtn")
            await page.wait_for_function(
                "document.getElementById('pageStatus').textContent === 'Batch 2'"
            )
            await page.wait_for_selector("#taskList > li")
            assert requests[-1]["cursor"] == ["20"]

            filters_before = {
                selector: await page.input_value(selector)
                for selector in ("#country", "#topic", "#type", "#difficulty", "#sort")
            }
            count_before = await page.inner_text("#taskCount")
            page_status_before = await page.inner_text("#pageStatus")
            assert filters_before == {
                "#country": "Q1033",
                "#topic": "writers",
                "#type": "any",
                "#difficulty": "intermediate",
                "#sort": "title",
            }
            assert count_before == "20 of 40 tasks"
            assert page_status_before == "Batch 2"

            card = page.locator("#taskList > li").nth(5)
            title_href = await card.locator(".task-title").get_attribute("href")
            wikidata_href = await card.locator(".task-open a").get_attribute("href")
            assert title_href.startswith("/tasks/Q206/missing_place_of_birth?")
            assert wikidata_href == "https://www.wikidata.org/wiki/Q206"

            await card.scroll_into_view_if_needed()
            scroll_before = await page.evaluate("() => window.scrollY")
            trigger = card.locator("[data-task-edit]")
            await trigger.click()
            editor = card.locator("[data-task-editor]")
            await editor.wait_for(state="visible")

            assert await trigger.get_attribute("aria-expanded") == "true"
            assert await editor.get_attribute("aria-label") == (
                "Edit task: missing_place_of_birth for Editor Task 6"
            )
            assert await editor.locator(".task-editor-heading").inner_text() == (
                "Edit task: missing_place_of_birth"
            )
            assert await editor.locator('input[name="label"]').input_value() == (
                "Editor Task 6"
            )
            assert await editor.locator('textarea[name="action"]').input_value() == (
                "Find place of birth 6"
            )
            assert await editor.locator('textarea[name="hint"]').input_value() == (
                "Use source 6."
            )

            assert urllib.parse.urlparse(page.url).path == "/"
            assert {
                selector: await page.input_value(selector)
                for selector in ("#country", "#topic", "#type", "#difficulty", "#sort")
            } == filters_before
            assert await page.inner_text("#taskCount") == count_before
            assert await page.inner_text("#pageStatus") == page_status_before
            assert await page.is_visible("#resultsBar")
            assert not await page.is_disabled("#previousPageBtn")
            scroll_after = await page.evaluate("() => window.scrollY")
            assert abs(scroll_after - scroll_before) <= 5

            await editor.locator("[data-task-editor-cancel]").click()
            await editor.wait_for(state="hidden")
            await page.wait_for_function(
                "!new URLSearchParams(window.location.search).has('editor')"
            )
            assert await trigger.get_attribute("aria-expanded") == "false"
            assert abs(await page.evaluate("() => window.scrollY") - scroll_before) <= 5
            assert await page.inner_text("#taskCount") == count_before
            assert await page.is_visible("#resultsBar")

            other_card = page.locator("#taskList > li").nth(6)
            other_trigger = other_card.locator("[data-task-edit]")
            await other_trigger.click()
            other_editor = other_card.locator("[data-task-editor]")
            await other_editor.wait_for(state="visible")
            assert await other_editor.locator(".task-editor-heading").inner_text() == (
                "Edit task: missing_description"
            )
            assert await page.locator("#taskList [data-task-editor]:not([hidden])").count() == 1
            assert await card.locator("[data-task-editor]").is_hidden()
            assert urllib.parse.urlparse(page.url).path == "/"
            assert await page.inner_text("#pageStatus") == page_status_before
            assert page_errors == []

            await page.keyboard.press("Escape")
            await other_editor.wait_for(state="hidden")
            await page.wait_for_function(
                "!new URLSearchParams(window.location.search).has('editor')"
            )
            assert await page.inner_text("#taskCount") == count_before
            assert await page.is_visible("#resultsBar")

            await trigger.click()
            await editor.wait_for(state="visible")
            await page.wait_for_function(
                "new URLSearchParams(window.location.search).get('editor') "
                "=== 'Q206:missing_place_of_birth'"
            )
            editor_url = page.url

            await page.go_back()
            await editor.wait_for(state="hidden")
            assert "editor=" not in page.url
            assert urllib.parse.urlparse(page.url).path == "/"
            assert await page.inner_text("#taskCount") == count_before
            assert await page.inner_text("#pageStatus") == page_status_before
            assert await page.is_visible("#resultsBar")
            assert {
                selector: await page.input_value(selector)
                for selector in ("#country", "#topic", "#type", "#difficulty", "#sort")
            } == filters_before

            await page.go_forward()
            await editor.wait_for(state="visible")
            assert page.url == editor_url
            assert await editor.locator(".task-editor-heading").inner_text() == (
                "Edit task: missing_place_of_birth"
            )
            assert await page.inner_text("#taskCount") == count_before
            assert await page.is_visible("#resultsBar")

            await page.keyboard.press("Escape")
            await editor.wait_for(state="hidden")
            await page.wait_for_function(
                "!new URLSearchParams(window.location.search).has('editor')"
            )
            assert urllib.parse.urlparse(page.url).path == "/"

            scroll_before_reload = await page.evaluate("() => window.scrollY")
            await trigger.click()
            await editor.wait_for(state="visible")
            await page.wait_for_function(
                "new URLSearchParams(window.location.search).get('editor') "
                "=== 'Q206:missing_place_of_birth'"
            )
            await page.reload(wait_until="domcontentloaded")
            await page.wait_for_function(
                "document.querySelector('#country').options.length > 0"
            )
            restored_card = page.locator("#taskList > li").nth(5)
            restored_editor = restored_card.locator("[data-task-editor]")
            await restored_editor.wait_for(state="visible")

            assert await restored_editor.locator(".task-editor-heading").inner_text() == (
                "Edit task: missing_place_of_birth"
            )
            assert {
                selector: await page.input_value(selector)
                for selector in ("#country", "#topic", "#type", "#difficulty", "#sort")
            } == filters_before
            assert await page.inner_text("#taskCount") == count_before
            assert await page.inner_text("#pageStatus") == page_status_before
            assert await page.is_visible("#resultsBar")
            assert not await page.is_disabled("#previousPageBtn")
            assert abs(
                await page.evaluate("() => window.scrollY") - scroll_before_reload
            ) <= 5
            assert page_errors == []
        finally:
            await browser.close()


def test_browser_smoke_inline_editor_preserves_filtered_results(live_server):
    _run_browser_scenario(_inline_editor_context_flow, live_server)


async def _discard_guard_flow(base_url):
    tasks = [
        _task_payload(
            qid="Q301",
            label="First Task",
            task_type="missing_birthdate",
            difficulty="beginner",
        ),
        _task_payload(
            qid="Q302",
            label="Second Task",
            task_type="missing_description",
            message="Missing description",
            action="Write a description",
            property_label="Description",
            difficulty="beginner",
        ),
    ]
    payload = _response_payload(tasks, total=2)

    async def mock_finder(route):
        await route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(payload),
        )

    async with playwright_api.async_playwright() as playwright:
        browser = await _launch_browser(playwright)
        try:
            page = await browser.new_page(viewport={"width": 1280, "height": 720})
            page_errors = []
            page.on("pageerror", lambda error: page_errors.append(str(error)))
            await page.route(re.compile(r".*/api/tasks/\?.*"), mock_finder)
            await page.goto(base_url, wait_until="domcontentloaded")
            await page.wait_for_function(
                "document.querySelector('#country').options.length > 0"
            )
            await page.select_option("#type", "any")
            await page.click("#findBtn")
            await page.wait_for_selector("#taskList > li")

            card_one = page.locator("#taskList > li").nth(0)
            card_two = page.locator("#taskList > li").nth(1)
            trigger_one = card_one.locator("[data-task-edit]")
            trigger_two = card_two.locator("[data-task-edit]")
            editor_one = card_one.locator("[data-task-editor]")
            editor_two = card_two.locator("[data-task-editor]")
            overlay = page.locator("[data-task-discard-overlay]")

            # Untouched forms close immediately without confirmation.
            await trigger_one.click()
            await editor_one.wait_for(state="visible")
            await editor_one.locator("[data-task-editor-cancel]").click()
            await editor_one.wait_for(state="hidden")
            await page.wait_for_function(
                "!new URLSearchParams(window.location.search).has('editor')"
            )
            assert await overlay.is_visible() is False

            # Dirty Cancel shows confirmation and preserves entered values.
            await trigger_one.click()
            await editor_one.wait_for(state="visible")
            label_input = editor_one.locator('input[name="label"]')
            await label_input.fill("Edited label")
            await editor_one.locator("[data-task-editor-cancel]").click()
            await overlay.wait_for(state="visible")
            assert await overlay.locator("#taskDiscardTitle").inner_text() == (
                "Discard unsaved changes?"
            )
            assert await editor_one.is_visible()
            assert await label_input.input_value() == "Edited label"
            assert "editor=" in page.url

            await overlay.locator("[data-task-discard-continue]").click()
            await overlay.wait_for(state="hidden")
            assert await editor_one.is_visible()
            assert await label_input.input_value() == "Edited label"

            # Escape on a dirty editor opens confirmation; Escape again continues.
            await page.keyboard.press("Escape")
            await overlay.wait_for(state="visible")
            assert await editor_one.is_visible()
            await page.keyboard.press("Escape")
            await overlay.wait_for(state="hidden")
            assert await editor_one.is_visible()
            assert await label_input.input_value() == "Edited label"

            # Confirmation backdrop clicks keep editing without discarding.
            await editor_one.locator("[data-task-editor-cancel]").click()
            await overlay.wait_for(state="visible")
            await overlay.click(position={"x": 4, "y": 4})
            await overlay.wait_for(state="hidden")
            assert await editor_one.is_visible()
            assert await label_input.input_value() == "Edited label"

            # Browser Back on a dirty editor keeps it open and asks first.
            await page.go_back()
            await overlay.wait_for(state="visible")
            assert await editor_one.is_visible()
            await page.wait_for_function(
                "new URLSearchParams(window.location.search).get('editor') "
                "=== 'Q301:missing_birthdate'"
            )
            await overlay.locator("[data-task-discard-continue]").click()
            await overlay.wait_for(state="hidden")
            assert await editor_one.is_visible()
            assert await label_input.input_value() == "Edited label"

            # Explicit discard closes the editor and leaves results intact.
            await page.go_back()
            await overlay.wait_for(state="visible")
            assert await editor_one.is_visible()
            await overlay.locator("[data-task-discard-confirm]").click()
            await overlay.wait_for(state="hidden")
            await editor_one.wait_for(state="hidden")
            await page.wait_for_function(
                "!new URLSearchParams(window.location.search).has('editor')"
            )
            assert await page.is_visible("#resultsBar")
            assert await page.inner_text("#taskCount") == "2 tasks"

            # Reopening shows the saved task values, not discarded edits.
            await trigger_one.click()
            await editor_one.wait_for(state="visible")
            assert await label_input.input_value() == "First Task"

            # Switching to another task with unsaved changes also guards.
            await label_input.fill("Another edit")
            await trigger_two.click()
            await overlay.wait_for(state="visible")
            assert await editor_one.is_visible()
            assert await editor_two.is_hidden()
            await overlay.locator("[data-task-discard-confirm]").click()
            await overlay.wait_for(state="hidden")
            await editor_one.wait_for(state="hidden")
            await editor_two.wait_for(state="visible")
            assert await editor_two.locator(".task-editor-heading").inner_text() == (
                "Edit task: missing_description"
            )
            await page.wait_for_function(
                "new URLSearchParams(window.location.search).get('editor') "
                "=== 'Q302:missing_description'"
            )

            # Clean Escape still closes immediately.
            await page.keyboard.press("Escape")
            await editor_two.wait_for(state="hidden")
            await page.wait_for_function(
                "!new URLSearchParams(window.location.search).has('editor')"
            )
            assert await overlay.is_visible() is False

            # Saving closes immediately without confirmation and updates the card.
            await trigger_one.click()
            await editor_one.wait_for(state="visible")
            await label_input.fill("Saved label")
            await editor_one.locator(".task-editor-save").click()
            await editor_one.wait_for(state="hidden")
            await page.wait_for_function(
                "!new URLSearchParams(window.location.search).has('editor')"
            )
            assert await overlay.is_visible() is False
            assert await card_one.locator(".task-title").inner_text() == "Saved label"
            assert await page.inner_text("#taskCount") == "2 tasks"
            assert page_errors == []
        finally:
            await browser.close()


def test_browser_smoke_editor_dirty_state_and_discard_confirmation(live_server):
    _run_browser_scenario(_discard_guard_flow, live_server)


async def _reference_prerequisite_flow(base_url):
    tasks = [
        _task_payload(
            qid="Q401",
            label="Reference Task",
            task_type="missing_reference",
            message="This item likely lacks references",
            action="Add a reliable source to support one of the statements",
            property_label="Reference",
            difficulty="beginner",
        ),
        _task_payload(
            qid="Q402",
            label="Instant Task",
            task_type="missing_birthdate",
            difficulty="beginner",
        ),
    ]
    payload = _response_payload(tasks, total=2)
    entity_requests = []
    first_started = asyncio.Event()
    release_first = asyncio.Event()
    second_started = asyncio.Event()
    release_second = asyncio.Event()
    success_entity = {
        "qid": "Q401",
        "entity": {
            "id": "Q401",
            "claims": {
                "P27": [
                    {
                        "id": "Q401$statement-1",
                        "mainsnak": {
                            "datavalue": {"value": {"id": "Q1033"}}
                        },
                        "references": [],
                    }
                ]
            },
        },
    }

    async def mock_finder(route):
        await route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(payload),
        )

    async def mock_entity(route):
        entity_requests.append(route.request.url)
        if len(entity_requests) == 1:
            first_started.set()
            await release_first.wait()
            await route.fulfill(
                status=502,
                content_type="application/json",
                body=json.dumps({
                    "error": "Could not load current Wikidata data. Please try again."
                }),
            )
        else:
            second_started.set()
            await release_second.wait()
            await route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps(success_entity),
            )

    async with playwright_api.async_playwright() as playwright:
        browser = await _launch_browser(playwright)
        try:
            page = await browser.new_page(viewport={"width": 1280, "height": 720})
            page_errors = []
            page.on("pageerror", lambda error: page_errors.append(str(error)))
            await page.route(re.compile(r".*/api/tasks/\?.*"), mock_finder)
            await page.route(
                re.compile(r".*/api/tasks/entities/Q401"),
                mock_entity,
            )
            await page.goto(base_url, wait_until="domcontentloaded")
            await page.wait_for_function(
                "document.querySelector('#country').options.length > 0"
            )
            await page.select_option("#topic", "politicians")
            await page.select_option("#type", "any")
            await page.select_option("#difficulty", "beginner")
            await page.click("#findBtn")
            await page.wait_for_selector("#taskList > li")

            card_reference = page.locator("#taskList > li").nth(0)
            card_instant = page.locator("#taskList > li").nth(1)
            reference_editor = card_reference.locator("[data-task-editor]")
            instant_editor = card_instant.locator("[data-task-editor]")

            # Task types that do not need entity data still open immediately.
            await card_instant.locator("[data-task-edit]").click()
            await instant_editor.wait_for(state="visible")
            assert await instant_editor.locator(
                "[data-task-editor-loading]"
            ).is_hidden()
            assert await instant_editor.locator("[data-task-editor-form]").is_visible()
            await instant_editor.locator("[data-task-editor-cancel]").click()
            await instant_editor.wait_for(state="hidden")
            await page.wait_for_function(
                "!new URLSearchParams(window.location.search).has('editor')"
            )

            filters_before = {
                selector: await page.input_value(selector)
                for selector in ("#country", "#topic", "#type", "#difficulty", "#sort")
            }
            count_before = await page.inner_text("#taskCount")

            trigger = card_reference.locator("[data-task-edit]")
            await trigger.click()
            await reference_editor.wait_for(state="visible")
            loading = reference_editor.locator("[data-task-editor-loading]")
            error_box = reference_editor.locator("[data-task-editor-error]")
            form = reference_editor.locator("[data-task-editor-form]")
            save_button = reference_editor.locator(".task-editor-save")

            await loading.wait_for(state="visible")
            assert "Loading" in await loading.inner_text()
            assert "missing_reference" in await loading.inner_text()
            assert "Q401" in await loading.inner_text()
            assert await form.is_hidden()
            assert await save_button.is_disabled()
            assert await reference_editor.get_attribute(
                "data-prerequisite-state"
            ) == "loading"
            await asyncio.wait_for(first_started.wait(), timeout=5)
            assert len(entity_requests) == 1
            assert "editor=Q401%3Amissing_reference" in page.url

            # Submitting before data arrives is blocked.
            await form.evaluate(
                "form => form.dispatchEvent(new Event("
                "'submit', {bubbles: true, cancelable: true}))"
            )
            assert await reference_editor.is_visible()
            assert await card_reference.locator(".task-title").inner_text() == (
                "Reference Task"
            )

            release_first.set()
            await error_box.wait_for(state="visible")
            error_text = await error_box.inner_text()
            assert "Could not load current Wikidata data" in error_text
            assert "missing_reference" in error_text
            assert await form.is_hidden()
            assert await save_button.is_disabled()
            assert await reference_editor.is_visible()
            assert await page.inner_text("#taskCount") == count_before
            assert await page.is_visible("#resultsBar")
            assert {
                selector: await page.input_value(selector)
                for selector in ("#country", "#topic", "#type", "#difficulty", "#sort")
            } == filters_before

            retry = reference_editor.locator("[data-task-editor-retry]")
            await retry.wait_for(state="visible")
            await retry.click()
            await loading.wait_for(state="visible")
            await asyncio.wait_for(second_started.wait(), timeout=5)
            assert len(entity_requests) == 2
            assert await error_box.is_hidden()
            assert await form.is_hidden()
            assert await save_button.is_disabled()
            assert "Loading" in await loading.inner_text()
            assert await page.inner_text("#taskCount") == count_before
            assert "editor=Q401%3Amissing_reference" in page.url

            release_second.set()
            await form.wait_for(state="visible")
            assert await loading.is_hidden()
            assert await error_box.is_hidden()
            assert not await save_button.is_disabled()
            assert await reference_editor.get_attribute(
                "data-prerequisite-state"
            ) == "ready"
            prerequisite = reference_editor.locator(
                "[data-task-editor-prerequisite]"
            )
            assert await prerequisite.is_visible()
            statement_select = prerequisite.locator(
                "[data-task-editor-statement]"
            )
            assert await statement_select.locator("option").count() == 1
            assert await statement_select.input_value() == "Q401$statement-1"
            assert "Q1033" in await statement_select.locator("option").inner_text()
            statement_field = reference_editor.locator(
                '[data-task-editor-field="statement"]'
            )
            assert await statement_field.locator(
                ".task-editor-required"
            ).count() == 1
            assert await statement_select.get_attribute("required") is not None
            assert await statement_select.get_attribute(
                "aria-required"
            ) == "true"
            assert await statement_field.locator(
                ".task-editor-field-help"
            ).inner_text() == (
                "Select the statement that should receive the reference."
            )
            validation = reference_editor.locator(
                "[data-task-editor-validation]"
            )
            assert await validation.get_attribute("role") == "alert"

            await statement_select.evaluate("select => { select.value = ''; }")
            await save_button.click()
            await validation.wait_for(state="visible")
            assert "Select a statement to reference." in await validation.inner_text()
            assert await reference_editor.is_visible()
            assert await statement_select.get_attribute(
                "aria-invalid"
            ) == "true"
            await statement_select.select_option("Q401$statement-1")
            await validation.wait_for(state="hidden")

            label_input = reference_editor.locator('input[name="label"]')
            await label_input.fill("Reference Task Updated")
            await save_button.click()
            await reference_editor.wait_for(state="hidden")
            await page.wait_for_function(
                "!new URLSearchParams(window.location.search).has('editor')"
            )
            assert await card_reference.locator(".task-title").inner_text() == (
                "Reference Task Updated"
            )
            assert await page.inner_text("#taskCount") == count_before
            assert await page.is_visible("#resultsBar")
            assert page_errors == []
        finally:
            await browser.close()


def test_browser_smoke_prerequisite_loading_failure_and_retry(live_server):
    _run_browser_scenario(_reference_prerequisite_flow, live_server)


async def _task_detail_shared_editor_flow(base_url):
    entity_started = asyncio.Event()
    release_entity = asyncio.Event()
    entity_requests = []
    success_entity = {
        "qid": "Q42",
        "entity": {
            "id": "Q42",
            "claims": {
                "P27": [
                    {
                        "id": "Q42$statement-1",
                        "mainsnak": {
                            "datavalue": {"value": {"id": "Q1033"}}
                        },
                        "references": [],
                    }
                ]
            },
        },
    }

    async def mock_entity(route):
        entity_requests.append(route.request.url)
        entity_started.set()
        await release_entity.wait()
        await route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(success_entity),
        )

    async with playwright_api.async_playwright() as playwright:
        browser = await _launch_browser(playwright)
        try:
            page = await browser.new_page(viewport={"width": 1280, "height": 720})
            page_errors = []
            page.on("pageerror", lambda error: page_errors.append(str(error)))
            await page.route(
                re.compile(r".*/api/tasks/entities/Q42"),
                mock_entity,
            )

            await page.goto(
                base_url + "/tasks/Q42/missing_birthdate"
                "?label=Example%20Person&country=Nigeria&topic=musicians",
                wait_until="domcontentloaded",
            )
            trigger = page.locator("[data-task-detail-edit]")
            await trigger.wait_for(state="visible")
            assert await trigger.get_attribute("aria-label") == (
                "Edit task: missing_birthdate for Example Person"
            )
            wikidata_link = page.locator(".task-detail-edit-link")
            assert await wikidata_link.get_attribute("href") == (
                "https://www.wikidata.org/wiki/Q42"
            )
            assert await wikidata_link.inner_text() == (
                "Open and edit this item on Wikidata"
            )
            editor = page.locator("#taskDetailEditor")
            assert await editor.is_hidden()

            await trigger.click()
            await editor.wait_for(state="visible")
            assert await editor.locator(".task-editor-heading").inner_text() == (
                "Edit task: missing_birthdate"
            )
            assert await editor.locator("[data-task-editor-form]").is_visible()
            label_input = editor.locator('input[name="label"]')
            await label_input.fill("Updated Person")
            await editor.locator('textarea[name="action"]').fill(
                "Updated action guidance"
            )
            await editor.locator(".task-editor-save").click()
            await editor.wait_for(state="hidden")
            assert await page.locator("[data-task-detail-label]").first.inner_text() == (
                "Updated Person"
            )
            assert await page.locator("[data-task-detail-action]").inner_text() == (
                "Updated action guidance"
            )
            assert await wikidata_link.get_attribute("href") == (
                "https://www.wikidata.org/wiki/Q42"
            )

            await page.goto(
                base_url + "/tasks/Q42/missing_reference"
                "?label=Reference%20Person&country=Nigeria&topic=politicians",
                wait_until="domcontentloaded",
            )
            trigger_ref = page.locator("[data-task-detail-edit]")
            await trigger_ref.wait_for(state="visible")
            assert await trigger_ref.get_attribute("aria-label") == (
                "Edit task: missing_reference for Reference Person"
            )
            editor_ref = page.locator("#taskDetailEditor")
            await trigger_ref.click()
            await editor_ref.wait_for(state="visible")
            loading = editor_ref.locator("[data-task-editor-loading]")
            await loading.wait_for(state="visible")
            await asyncio.wait_for(entity_started.wait(), timeout=5)
            release_entity.set()
            form = editor_ref.locator("[data-task-editor-form]")
            await form.wait_for(state="visible")
            assert len(entity_requests) == 1
            assert await editor_ref.locator(
                ".task-editor-heading"
            ).inner_text() == "Edit task: missing_reference"
            statement_select = editor_ref.locator(
                "[data-task-editor-statement]"
            )
            assert await statement_select.locator("option").count() == 1
            assert await statement_select.input_value() == "Q42$statement-1"
            await page.keyboard.press("Escape")
            await editor_ref.wait_for(state="hidden")
            assert page_errors == []
        finally:
            await browser.close()


def test_browser_smoke_task_detail_reuses_shared_editor(live_server):
    _run_browser_scenario(_task_detail_shared_editor_flow, live_server)


async def _form_scaffold_validation_flow(base_url):
    task = _task_payload(
        qid="Q501",
        label="Scaffold Task",
        task_type="missing_birthdate",
        action="Original action",
        hint="Original hint",
        difficulty="beginner",
    )
    payload = _response_payload([task], total=1)

    async def mock_finder(route):
        await route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(payload),
        )

    async with playwright_api.async_playwright() as playwright:
        browser = await _launch_browser(playwright)
        try:
            page = await browser.new_page(viewport={"width": 1280, "height": 720})
            page_errors = []
            page.on("pageerror", lambda error: page_errors.append(str(error)))
            await page.route(re.compile(r".*/api/tasks/\?.*"), mock_finder)
            await page.goto(base_url, wait_until="domcontentloaded")
            await page.wait_for_function(
                "document.querySelector('#country').options.length > 0"
            )
            await page.click("#findBtn")
            await page.wait_for_selector("#taskList > li")

            trigger = page.locator("#taskList [data-task-edit]")
            editor = page.locator("#taskList [data-task-editor]")
            await trigger.click()
            await editor.wait_for(state="visible")

            form = editor.locator("[data-task-editor-form]")
            validation = editor.locator("[data-task-editor-validation]")
            label_field = editor.locator('[data-task-editor-field="label"]')
            action_field = editor.locator('[data-task-editor-field="action"]')
            hint_field = editor.locator('[data-task-editor-field="hint"]')
            label_input = label_field.locator("input")
            action_input = action_field.locator("textarea")
            submit_button = form.locator("[data-task-editor-submit]")

            assert await validation.get_attribute("role") == "alert"
            assert await validation.get_attribute("aria-live") == "assertive"
            assert await validation.is_hidden()
            assert "Task label" in await label_field.locator("label").inner_text()
            assert await label_field.locator(
                ".task-editor-required"
            ).count() == 1
            assert "required" in await label_field.locator(
                ".sr-only"
            ).inner_text()
            assert await label_input.get_attribute("required") is not None
            assert await label_input.get_attribute("aria-required") == "true"
            described_by = await label_input.get_attribute("aria-describedby")
            assert described_by
            assert "Shown as the task title in results." in await label_field.locator(
                ".task-editor-field-help"
            ).inner_text()
            assert "birth date" in await action_field.locator(
                ".task-editor-field-help"
            ).inner_text()
            assert await action_input.get_attribute("required") is not None
            assert await hint_field.locator(
                ".task-editor-required"
            ).count() == 0
            hint_input = hint_field.locator("textarea")
            assert await hint_input.get_attribute("required") is None
            assert await submit_button.inner_text() == "Save changes"
            assert await editor.locator("[data-task-editor-cancel]").inner_text() == (
                "Cancel"
            )

            await label_input.fill("")
            await action_input.fill("")
            await submit_button.click()
            await validation.wait_for(state="visible")
            summary = await validation.inner_text()
            assert "Please fix the following before saving:" in summary
            assert "Task label is required." in summary
            assert "What to do is required." in summary
            assert await label_input.get_attribute("aria-invalid") == "true"
            assert await action_input.get_attribute("aria-invalid") == "true"
            assert await label_field.locator("[data-field-error]").is_visible()
            assert await action_field.locator("[data-field-error]").is_visible()
            assert await editor.is_visible()
            assert await editor.get_attribute("data-submitting") == "false"
            assert "editor=Q501%3Amissing_birthdate" in page.url
            assert await page.inner_text("#taskCount") == "1 task"
            assert await page.is_visible("#resultsBar")

            await label_input.fill("Updated Scaffold Task")
            assert await label_input.get_attribute("aria-invalid") is None
            assert await label_field.locator("[data-field-error]").is_hidden()
            await action_input.fill("Updated guidance for editors")
            assert await validation.is_hidden()

            await page.evaluate("""() => {
                const form = document.querySelector(
                    "#taskList [data-task-editor-form]"
                );
                form.dispatchEvent(new Event("submit", {
                    bubbles: true,
                    cancelable: true
                }));
                form.dispatchEvent(new Event("submit", {
                    bubbles: true,
                    cancelable: true
                }));
            }""")
            await editor.wait_for(state="hidden")
            await page.wait_for_function(
                "!new URLSearchParams(window.location.search).has('editor')"
            )
            assert await page.locator("#taskList .task-title").inner_text() == (
                "Updated Scaffold Task"
            )
            assert await editor.get_attribute("data-submitting") == "true"
            assert await submit_button.inner_text() == "Saving…"
            assert await submit_button.is_disabled()
            assert urllib.parse.urlparse(page.url).path == "/"

            await trigger.click()
            await editor.wait_for(state="visible")
            assert await editor.get_attribute("data-submitting") == "false"
            assert await submit_button.inner_text() == "Save changes"
            assert not await submit_button.is_disabled()
            assert await label_input.input_value() == "Updated Scaffold Task"
            assert await validation.is_hidden()
            await editor.locator("[data-task-editor-cancel]").click()
            await editor.wait_for(state="hidden")
            await page.wait_for_function(
                "!new URLSearchParams(window.location.search).has('editor')"
            )
            assert page_errors == []
        finally:
            await browser.close()


def test_browser_smoke_shared_form_scaffold_validation(live_server):
    _run_browser_scenario(_form_scaffold_validation_flow, live_server)


async def _task_type_registry_flow(base_url):
    task_known = _task_payload(
        qid="Q601",
        label="Birthdate Task",
        task_type="missing_birthdate",
        action="Add a birth date",
        hint="Use a reliable source.",
        difficulty="beginner",
    )
    task_unregistered = _task_payload(
        qid="Q602",
        label="Award Task",
        task_type="missing_award",
        action="Add an award",
        hint="Use an awards database.",
        difficulty="beginner",
    )
    payload = _response_payload([task_known, task_unregistered], total=2)

    async def mock_finder(route):
        await route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(payload),
        )

    async with playwright_api.async_playwright() as playwright:
        browser = await _launch_browser(playwright)
        try:
            page = await browser.new_page(viewport={"width": 1280, "height": 720})
            page_errors = []
            page.on("pageerror", lambda error: page_errors.append(str(error)))
            await page.route(re.compile(r".*/api/tasks/\?.*"), mock_finder)
            await page.goto(base_url, wait_until="domcontentloaded")
            await page.wait_for_function(
                "document.querySelector('#country').options.length > 0"
            )
            await page.select_option("#type", "any")
            await page.click("#findBtn")
            await page.wait_for_selector("#taskList > li")

            registry = await page.evaluate("""() => {
                const api = window.ScoutTaskEditor;
                const keys = Object.keys(api.TASK_TYPE_EDITORS);
                const entries = keys.map(key => {
                    const entry = api.getTaskTypeEditor(key);
                    return {
                        key,
                        fields: entry.form.fields.length,
                        builder: typeof entry.buildPayload === "function",
                        message: entry.successMessage({
                            qid: "Q999",
                            taskType: key
                        }),
                        requiresEntityData: Boolean(entry.requiresEntityData),
                        entityPropertyId: entry.entityPropertyId || null
                    };
                });
                return { keys, entries };
            }""")
            assert set(registry["keys"]) >= {
                "missing_birthdate",
                "missing_genre",
                "missing_description",
                "missing_reference",
                "missing_official_website",
                "missing_place_of_birth",
            }
            assert all(entry["fields"] > 0 for entry in registry["entries"])
            assert all(entry["builder"] for entry in registry["entries"])
            assert all(entry["message"] for entry in registry["entries"])
            assert len({entry["message"] for entry in registry["entries"]}) == (
                len(registry["entries"])
            )
            reference_entry = next(
                entry for entry in registry["entries"]
                if entry["key"] == "missing_reference"
            )
            assert reference_entry["requiresEntityData"] is True
            assert reference_entry["entityPropertyId"] == "P27"

            # Unregistered task types show a graceful unsupported message.
            card_known = page.locator("#taskList > li").nth(0)
            card_new = page.locator("#taskList > li").nth(1)
            await card_new.locator("[data-task-edit]").click()
            unsupported_editor = card_new.locator("[data-task-editor]")
            await unsupported_editor.wait_for(state="visible")
            unsupported = unsupported_editor.locator(
                "[data-task-editor-unsupported]"
            )
            assert await unsupported.is_visible()
            assert "Inline editing is not available" in await unsupported.inner_text()
            assert "missing_award" in await unsupported.inner_text()
            assert await unsupported_editor.locator(
                "[data-task-editor-form]"
            ).count() == 0
            await unsupported_editor.locator("[data-task-editor-cancel]").click()
            await unsupported_editor.wait_for(state="hidden")
            await page.wait_for_function(
                "!new URLSearchParams(window.location.search).has('editor')"
            )

            # Registering a new task type is enough to get a working editor.
            await page.evaluate("""() => {
                window.ScoutTaskEditor.registerTaskTypeEditor("missing_award", {
                    label: "Award received",
                    form: {
                        fields: [
                            {
                                name: "label",
                                label: "Task label",
                                type: "text",
                                required: true,
                                help: "Shown as the task title in results."
                            },
                            {
                                name: "action",
                                label: "What to do",
                                type: "textarea",
                                rows: 2,
                                required: true,
                                help: "Tell editors which award to add."
                            },
                            {
                                name: "hint",
                                label: "Where to look",
                                type: "textarea",
                                rows: 2,
                                required: false,
                                help: "Optional source suggestions."
                            },
                            {
                                name: "note",
                                label: "Reviewer note",
                                type: "text",
                                required: false,
                                help: "Optional internal note."
                            }
                        ]
                    },
                    buildPayload: (task, values) => ({
                        ...task,
                        label: values.label || task.qid,
                        action: values.action || task.action || "",
                        hint: values.hint || null,
                        note: values.note || null
                    }),
                    successMessage: (task) => (
                        `Award task guidance saved for ${task.qid}.`
                    )
                });
                renderTasks();
            }""")

            trigger_new = card_new.locator("[data-task-edit]")
            editor_new = card_new.locator("[data-task-editor]")
            await trigger_new.click()
            await editor_new.wait_for(state="visible")
            assert await editor_new.locator(".task-editor-heading").inner_text() == (
                "Edit task: missing_award"
            )
            form_new = editor_new.locator("[data-task-editor-form]")
            await form_new.wait_for(state="visible")
            note_field = editor_new.locator('[data-task-editor-field="note"]')
            assert await note_field.is_visible()
            assert await note_field.locator("input[name=\"note\"]").count() == 1
            await editor_new.locator('input[name="label"]').fill(
                "Updated Award Task"
            )
            await editor_new.locator('textarea[name="action"]').fill(
                "Nominate a notable award"
            )
            await note_field.locator('input[name="note"]').fill("Award note")
            await editor_new.locator("[data-task-editor-submit]").click()
            await editor_new.wait_for(state="hidden")
            await page.wait_for_function(
                "!new URLSearchParams(window.location.search).has('editor')"
            )
            assert await card_new.locator(".task-title").inner_text() == (
                "Updated Award Task"
            )
            status = page.locator("[data-task-editor-status]")
            assert await status.is_visible()
            assert await status.inner_text() == (
                "Award task guidance saved for Q602."
            )
            assert await page.inner_text("#taskCount") == "2 tasks"
            assert await page.is_visible("#resultsBar")

            # Built-in registrations use their own task-specific success message.
            await card_known.locator("[data-task-edit]").click()
            editor_known = card_known.locator("[data-task-editor]")
            await editor_known.wait_for(state="visible")
            await editor_known.locator("[data-task-editor-submit]").click()
            await editor_known.wait_for(state="hidden")
            await page.wait_for_function(
                "!new URLSearchParams(window.location.search).has('editor')"
            )
            assert await status.inner_text() == (
                "Date of birth task guidance saved for Q601."
            )
            assert await page.inner_text("#taskCount") == "2 tasks"
            assert page_errors == []
        finally:
            await browser.close()


def test_browser_smoke_task_type_editor_registry(live_server):
    _run_browser_scenario(_task_type_registry_flow, live_server)


async def _missing_genre_single_value_flow(base_url):
    task = _task_payload(
        qid="Q701",
        label="Genre Task",
        task_type="missing_genre",
        message="Missing music genre",
        action="Add the genre (e.g., Afrobeats, Hip-hop)",
        property_label="Genre (P136)",
        difficulty="intermediate",
        hint="Check album liner notes or music journalism.",
    )
    payload = _response_payload([task], total=1)

    async def mock_finder(route):
        await route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(payload),
        )

    async with playwright_api.async_playwright() as playwright:
        browser = await _launch_browser(playwright)
        try:
            page = await browser.new_page(viewport={"width": 1280, "height": 900})
            page_errors = []
            page.on("pageerror", lambda error: page_errors.append(str(error)))
            await page.route(re.compile(r".*/api/tasks/\?.*"), mock_finder)
            await page.goto(base_url, wait_until="domcontentloaded")
            await page.wait_for_function(
                "document.querySelector('#country').options.length > 0"
            )
            await page.select_option("#type", "any")
            await page.click("#findBtn")
            await page.wait_for_selector("#taskList > li")

            card = page.locator("#taskList > li").first
            trigger = card.locator("[data-task-edit]")
            editor = card.locator("[data-task-editor]")
            await trigger.click()
            await editor.wait_for(state="visible")
            assert await editor.locator(".task-editor-heading").inner_text() == (
                "Edit task: missing_genre"
            )

            genre_field = editor.locator(
                '[data-task-editor-field="genre"]'
            )
            assert await genre_field.is_visible()
            assert "Genre value" in await genre_field.locator("label").inner_text()
            assert await genre_field.locator(
                ".task-editor-required"
            ).count() == 1
            genre_input = genre_field.locator('input[name="genre"]')
            assert await genre_input.count() == 1
            assert await genre_input.get_attribute("type") == "text"
            assert await genre_input.get_attribute("required") is not None
            assert await genre_input.get_attribute("aria-required") == "true"
            assert await genre_input.get_attribute("multiple") is None
            genre_help = await genre_field.locator(
                ".task-editor-field-help"
            ).inner_text()
            assert "one genre per save" in genre_help
            assert "separate submissions" in genre_help
            assert await editor.locator('input[name="genre"]').count() == 1

            registry_contract = await page.evaluate("""() => {
                const api = window.ScoutTaskEditor;
                const entry = api.getTaskTypeEditor("missing_genre");
                const field = entry.form.fields.find(
                    item => item.name === "genre"
                );
                const baseTask = {
                    qid: "Q701",
                    taskType: "missing_genre",
                    label: "Genre Task",
                    action: "Old action",
                    hint: "Old hint"
                };
                const values = {
                    label: "Genre Task",
                    action: "New action",
                    hint: "New hint"
                };
                const payload = entry.buildPayload(baseTask, {
                    ...values,
                    genre: "  Afrobeats  "
                });
                const clearedPayload = entry.buildPayload(baseTask, {
                    ...values,
                    genre: ""
                });
                return {
                    fieldName: field.name,
                    fieldRequired: Boolean(field.required),
                    fieldMultiple: field.multiple,
                    genre: payload.genre,
                    genreType: typeof payload.genre,
                    hasGenres: Object.prototype.hasOwnProperty.call(
                        payload,
                        "genres"
                    ),
                    clearedGenre: clearedPayload.genre,
                    clearedHasGenres: Object.prototype.hasOwnProperty.call(
                        clearedPayload,
                        "genres"
                    )
                };
            }""")
            assert registry_contract["fieldName"] == "genre"
            assert registry_contract["fieldRequired"] is True
            assert registry_contract["fieldMultiple"] is False
            assert registry_contract["genre"] == "Afrobeats"
            assert registry_contract["genreType"] == "string"
            assert registry_contract["hasGenres"] is False
            assert registry_contract["clearedGenre"] is None
            assert registry_contract["clearedHasGenres"] is False

            validation = editor.locator("[data-task-editor-validation]")
            submit_button = editor.locator("[data-task-editor-submit]")
            await submit_button.click()
            await validation.wait_for(state="visible")
            assert "Enter one genre value." in await validation.inner_text()
            assert await genre_input.get_attribute("aria-invalid") == "true"
            assert await genre_field.locator("[data-field-error]").is_visible()
            assert await editor.is_visible()
            assert "editor=Q701%3Amissing_genre" in page.url

            await genre_input.fill("Afrobeats")
            assert await validation.is_hidden()
            assert await genre_input.get_attribute("aria-invalid") is None
            await submit_button.click()
            await editor.wait_for(state="hidden")
            await page.wait_for_function(
                "!new URLSearchParams(window.location.search).has('editor')"
            )
            status = page.locator("[data-task-editor-status]")
            assert await status.is_visible()
            assert await status.inner_text() == (
                "Genre task guidance saved for Q701."
            )
            stored = await page.evaluate("""() => {
                const task = currentTasks[0];
                return {
                    genre: task.genre,
                    hasGenres: Object.prototype.hasOwnProperty.call(
                        task,
                        "genres"
                    )
                };
            }""")
            assert stored["genre"] == "Afrobeats"
            assert stored["hasGenres"] is False

            await trigger.click()
            await editor.wait_for(state="visible")
            assert await genre_input.input_value() == "Afrobeats"
            await editor.locator("[data-task-editor-cancel]").click()
            await editor.wait_for(state="hidden")
            await page.wait_for_function(
                "!new URLSearchParams(window.location.search).has('editor')"
            )
            assert page_errors == []
        finally:
            await browser.close()


def test_browser_smoke_missing_genre_single_value_editor(live_server):
    _run_browser_scenario(_missing_genre_single_value_flow, live_server)


async def _missing_description_language_flow(base_url):
    tasks = [
        _task_payload(
            qid="Q801",
            label="French Description Task",
            task_type="missing_description",
            message="Missing description",
            action="Write a description",
            property_label="Description",
            difficulty="beginner",
            hint="Check reliable sources.",
        ),
        _task_payload(
            qid="Q802",
            label="English Description Task",
            task_type="missing_description",
            message="Missing description",
            action="Write a description",
            property_label="Description",
            difficulty="beginner",
            hint="Check reliable sources.",
        ),
        _task_payload(
            qid="Q803",
            label="Spanish Description Task",
            task_type="missing_description",
            message="Missing description",
            action="Write a description",
            property_label="Description",
            difficulty="beginner",
            hint="Check reliable sources.",
        ),
        _task_payload(
            qid="Q804",
            label="Unspecified Language Task",
            task_type="missing_description",
            message="Missing description",
            action="Write a description",
            property_label="Description",
            difficulty="beginner",
            hint="Check reliable sources.",
        ),
    ]
    tasks[0]["language"] = "fr"
    tasks[1]["language"] = "en"
    tasks[2]["language"] = "es"
    payload = _response_payload(tasks, total=4)

    async def mock_finder(route):
        await route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(payload),
        )

    async with playwright_api.async_playwright() as playwright:
        browser = await _launch_browser(playwright)
        try:
            page = await browser.new_page(viewport={"width": 1280, "height": 900})
            page_errors = []
            page.on("pageerror", lambda error: page_errors.append(str(error)))
            await page.route(re.compile(r".*/api/tasks/\?.*"), mock_finder)
            await page.goto(base_url, wait_until="domcontentloaded")
            await page.wait_for_function(
                "document.querySelector('#country').options.length > 0"
            )
            await page.select_option("#type", "any")
            await page.click("#findBtn")
            await page.wait_for_selector("#taskList > li")

            registry_contract = await page.evaluate("""() => {
                const api = window.ScoutTaskEditor;
                const entry = api.getTaskTypeEditor("missing_description");
                const field = entry.form.fields.find(
                    item => item.name === "language"
                );
                const baseTask = {
                    qid: "Q899",
                    taskType: "missing_description",
                    label: "Label",
                    action: "Action",
                    hint: "Hint"
                };
                const values = {
                    label: "New label",
                    action: "New action",
                    hint: "New hint"
                };
                const built = {};
                ["fr", "es", "zh-hans", "en"].forEach(code => {
                    const task = { ...baseTask, language: code };
                    built[code] = entry.buildPayload(task, values).language;
                });
                const missingPayload = entry.buildPayload(baseTask, values);
                return {
                    fieldType: field.type,
                    fieldLabel: field.label,
                    fieldRequired: Boolean(field.required),
                    built,
                    missingLanguage: missingPayload.language,
                    missingHasLanguage: Object.prototype.hasOwnProperty.call(
                        missingPayload,
                        "language"
                    )
                };
            }""")
            assert registry_contract["fieldType"] == "language"
            assert registry_contract["fieldLabel"] == "Description language"
            assert registry_contract["fieldRequired"] is False
            assert registry_contract["built"] == {
                "fr": "fr",
                "es": "es",
                "zh-hans": "zh-hans",
                "en": "en",
            }
            assert registry_contract["missingLanguage"] is None
            assert registry_contract["missingHasLanguage"] is True

            card_fr = page.locator("#taskList > li").nth(0)
            trigger_fr = card_fr.locator("[data-task-edit]")
            editor_fr = card_fr.locator("[data-task-editor]")
            await trigger_fr.click()
            await editor_fr.wait_for(state="visible")

            language_field = editor_fr.locator(
                '[data-task-editor-field="language"]'
            )
            assert await language_field.is_visible()
            assert await editor_fr.locator(".task-editor-heading").inner_text() == (
                "Edit task: missing_description"
            )
            assert "Description language" in await language_field.locator(
                ".task-editor-language-label"
            ).inner_text()
            assert "task metadata" in await language_field.locator(
                ".task-editor-field-help"
            ).inner_text()
            language_panel = language_field.locator(
                "[data-task-editor-language]"
            )
            assert await language_panel.get_attribute(
                "data-language-code"
            ) == "fr"
            assert await language_field.locator(
                "[data-task-editor-language-name]"
            ).inner_text() == "French"
            assert await language_field.locator(
                "[data-task-editor-language-code]"
            ).inner_text() == "fr"
            guidance_fr = await language_field.locator(
                "[data-task-editor-language-guidance]"
            ).inner_text()
            assert "French (fr)" in guidance_fr
            assert "language code fr" in guidance_fr
            assert "saved" in guidance_fr
            mismatch_fr = await language_field.locator(
                "[data-task-editor-language-mismatch]"
            ).inner_text()
            assert "English (en)" in mismatch_fr
            assert "French (fr)" in mismatch_fr
            assert await editor_fr.locator('[name="language"]').count() == 0

            await editor_fr.locator('textarea[name="hint"]').fill(
                "Check French-language sources."
            )
            await editor_fr.locator("[data-task-editor-submit]").click()
            await editor_fr.wait_for(state="hidden")
            await page.wait_for_function(
                "!new URLSearchParams(window.location.search).has('editor')"
            )
            status = page.locator("[data-task-editor-status]")
            assert await status.is_visible()
            assert await status.inner_text() == (
                "Description task guidance saved for Q801."
            )
            saved = await page.evaluate("""() => {
                const task = currentTasks[0];
                return { language: task.language, hint: task.hint };
            }""")
            assert saved == {
                "language": "fr",
                "hint": "Check French-language sources.",
            }

            await trigger_fr.click()
            await editor_fr.wait_for(state="visible")
            assert await editor_fr.locator(
                "[data-task-editor-language-code]"
            ).inner_text() == "fr"
            await editor_fr.locator("[data-task-editor-cancel]").click()
            await editor_fr.wait_for(state="hidden")
            await page.wait_for_function(
                "!new URLSearchParams(window.location.search).has('editor')"
            )

            card_en = page.locator("#taskList > li").nth(1)
            editor_en = card_en.locator("[data-task-editor]")
            await card_en.locator("[data-task-edit]").click()
            await editor_en.wait_for(state="visible")
            language_en = editor_en.locator(
                '[data-task-editor-field="language"]'
            )
            assert await language_en.locator(
                "[data-task-editor-language-code]"
            ).inner_text() == "en"
            assert await language_en.locator(
                "[data-task-editor-language-name]"
            ).inner_text() == "English"
            guidance_en = await language_en.locator(
                "[data-task-editor-language-guidance]"
            ).inner_text()
            assert "English (en)" in guidance_en
            assert "language code en" in guidance_en
            assert await language_en.locator(
                "[data-task-editor-language-mismatch]"
            ).count() == 0
            await editor_en.locator("[data-task-editor-cancel]").click()
            await editor_en.wait_for(state="hidden")
            await page.wait_for_function(
                "!new URLSearchParams(window.location.search).has('editor')"
            )

            card_es = page.locator("#taskList > li").nth(2)
            editor_es = card_es.locator("[data-task-editor]")
            await card_es.locator("[data-task-edit]").click()
            await editor_es.wait_for(state="visible")
            language_es = editor_es.locator(
                '[data-task-editor-field="language"]'
            )
            assert await language_es.locator(
                "[data-task-editor-language-code]"
            ).inner_text() == "es"
            assert await language_es.locator(
                "[data-task-editor-language-name]"
            ).inner_text() == "Spanish"
            mismatch_es = await language_es.locator(
                "[data-task-editor-language-mismatch]"
            ).inner_text()
            assert "Spanish (es)" in mismatch_es
            assert "English (en)" in mismatch_es
            await editor_es.locator("[data-task-editor-cancel]").click()
            await editor_es.wait_for(state="hidden")
            await page.wait_for_function(
                "!new URLSearchParams(window.location.search).has('editor')"
            )

            card_missing = page.locator("#taskList > li").nth(3)
            editor_missing = card_missing.locator("[data-task-editor]")
            await card_missing.locator("[data-task-edit]").click()
            await editor_missing.wait_for(state="visible")
            language_missing = editor_missing.locator(
                '[data-task-editor-field="language"]'
            )
            missing_notice = language_missing.locator(
                "[data-task-editor-language-missing]"
            )
            assert await missing_notice.is_visible()
            assert await missing_notice.inner_text() == (
                "Language not specified in task metadata."
            )
            assert await language_missing.locator(
                "[data-task-editor-language-code]"
            ).count() == 0
            assert await language_missing.locator(
                "[data-task-editor-language-mismatch]"
            ).count() == 0
            await editor_missing.locator("[data-task-editor-submit]").click()
            await editor_missing.wait_for(state="hidden")
            await page.wait_for_function(
                "!new URLSearchParams(window.location.search).has('editor')"
            )
            assert await status.inner_text() == (
                "Description task guidance saved for Q804."
            )
            missing_saved = await page.evaluate("""() => {
                const task = currentTasks[3];
                return {
                    language: task.language,
                    hasLanguage: Object.prototype.hasOwnProperty.call(
                        task,
                        "language"
                    )
                };
            }""")
            assert missing_saved == {"language": None, "hasLanguage": True}
            assert page_errors == []
        finally:
            await browser.close()


def test_browser_smoke_missing_description_language_editor(live_server):
    _run_browser_scenario(_missing_description_language_flow, live_server)


async def _inline_edit_funnel_analytics_flow(base_url):
    tasks = [
        _task_payload(
            qid="Q901",
            label="Analytics Task",
            task_type="missing_birthdate",
            message="Missing date of birth",
            action="Add a birth date",
            property_label="Date of Birth (P569)",
            difficulty="beginner",
            hint="Use a reliable source.",
        ),
        _task_payload(
            qid="Q902",
            label="Genre Analytics Task",
            task_type="missing_genre",
            message="Missing music genre",
            action="Add a genre",
            property_label="Genre (P136)",
            difficulty="intermediate",
            hint="Check music sources.",
        ),
        _task_payload(
            qid="Q903",
            label="Broken Task",
            task_type="missing_broken",
            message="Broken task",
            action="Test failure handling",
            property_label="Broken (P999)",
            difficulty="beginner",
            hint="None.",
        ),
    ]
    payload = _response_payload(tasks, total=3)

    async def mock_finder(route):
        await route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(payload),
        )

    async with playwright_api.async_playwright() as playwright:
        browser = await _launch_browser(playwright)
        try:
            page = await browser.new_page(viewport={"width": 1280, "height": 900})
            page_errors = []
            analytics_requests = []
            page.on("pageerror", lambda error: page_errors.append(str(error)))
            page.on(
                "request",
                lambda request: analytics_requests.append(request.url)
                if request.url.endswith("/api/tasks/editor-events")
                else None,
            )
            await page.route(re.compile(r".*/api/tasks/\?.*"), mock_finder)
            await page.goto(base_url, wait_until="domcontentloaded")
            await page.wait_for_function(
                "document.querySelector('#country').options.length > 0"
            )
            await page.evaluate("""() => {
                const analytics = window.ScoutEditAnalytics;
                window.__analyticsRecorder = (
                    analytics.createFakeEditEventRecorder()
                );
                analytics.setEditEventRecorder(window.__analyticsRecorder);
                window.ScoutTaskEditor.registerTaskTypeEditor(
                    "missing_broken",
                    {
                        label: "Broken",
                        form: {
                            fields: [
                                {
                                    name: "label",
                                    label: "Task label",
                                    type: "text",
                                    required: true,
                                    help: "Shown as the task title."
                                },
                                {
                                    name: "action",
                                    label: "What to do",
                                    type: "textarea",
                                    rows: 2,
                                    required: true,
                                    help: "Tell editors what to do."
                                },
                                {
                                    name: "hint",
                                    label: "Where to look",
                                    type: "textarea",
                                    rows: 2,
                                    required: false,
                                    help: "Optional suggestions."
                                }
                            ]
                        },
                        buildPayload: function () {
                            throw new Error("simulated payload failure");
                        },
                        successMessage: "Broken task saved."
                    }
                );
            }""")
            await page.select_option("#type", "any")
            await page.click("#findBtn")
            await page.wait_for_selector("#taskList > li")

            card_birthdate = page.locator("#taskList > li").nth(0)
            trigger_birthdate = card_birthdate.locator("[data-task-edit]")
            editor_birthdate = card_birthdate.locator("[data-task-editor]")

            await trigger_birthdate.click()
            await editor_birthdate.wait_for(state="visible")
            events = await page.evaluate(
                "() => window.__analyticsRecorder.events.map("
                "event => ({ ...event }))"
            )
            assert events == [{
                "event": "editor_opened",
                "taskType": "missing_birthdate",
            }]

            await editor_birthdate.locator(
                "[data-task-editor-cancel]"
            ).click()
            await editor_birthdate.wait_for(state="hidden")
            await page.wait_for_function(
                "!new URLSearchParams(window.location.search).has('editor')"
            )
            events = await page.evaluate(
                "() => window.__analyticsRecorder.events.map("
                "event => ({ ...event }))"
            )
            assert events == [
                {"event": "editor_opened", "taskType": "missing_birthdate"},
                {"event": "editor_cancelled", "taskType": "missing_birthdate"},
            ]

            await trigger_birthdate.click()
            await editor_birthdate.wait_for(state="visible")
            await editor_birthdate.locator('input[name="label"]').fill(
                "Secret Private Label Value"
            )
            await editor_birthdate.locator('textarea[name="hint"]').fill(
                "Secret Hint Value"
            )
            await editor_birthdate.locator("[data-task-editor-submit]").click()
            await editor_birthdate.wait_for(state="hidden")
            await page.wait_for_function(
                "!new URLSearchParams(window.location.search).has('editor')"
            )
            events = await page.evaluate(
                "() => window.__analyticsRecorder.events.map("
                "event => ({ ...event }))"
            )
            assert events == [
                {"event": "editor_opened", "taskType": "missing_birthdate"},
                {"event": "editor_cancelled", "taskType": "missing_birthdate"},
                {"event": "editor_opened", "taskType": "missing_birthdate"},
                {"event": "editor_submitted", "taskType": "missing_birthdate"},
                {"event": "editor_succeeded", "taskType": "missing_birthdate"},
            ]
            serialized_events = json.dumps(events)
            assert "Secret Private Label Value" not in serialized_events
            assert "Secret Hint Value" not in serialized_events
            assert "Q901" not in serialized_events
            assert all(
                set(event) == {"event", "taskType"}
                for event in events
            )

            # Invalid submissions do not emit submitted/succeeded events.
            await trigger_birthdate.click()
            await editor_birthdate.wait_for(state="visible")
            label_input = editor_birthdate.locator('input[name="label"]')
            await label_input.fill("")
            await editor_birthdate.locator("[data-task-editor-submit]").click()
            validation = editor_birthdate.locator(
                "[data-task-editor-validation]"
            )
            await validation.wait_for(state="visible")
            events = await page.evaluate(
                "() => window.__analyticsRecorder.events.map("
                "event => ({ ...event }))"
            )
            assert len(events) == 6  # only the reopened editor_opened event

            await editor_birthdate.locator(
                "[data-task-editor-cancel]"
            ).click()
            overlay = page.locator("[data-task-discard-overlay]")
            await overlay.wait_for(state="visible")
            await overlay.locator("[data-task-discard-confirm]").click()
            await overlay.wait_for(state="hidden")
            await editor_birthdate.wait_for(state="hidden")
            await page.wait_for_function(
                "!new URLSearchParams(window.location.search).has('editor')"
            )
            events = await page.evaluate(
                "() => window.__analyticsRecorder.events.map("
                "event => ({ ...event }))"
            )
            assert events[-1] == {
                "event": "editor_cancelled",
                "taskType": "missing_birthdate",
            }

            # A failing payload builder records submitted then failed, and the
            # editor stays open for the contributor to recover or cancel.
            card_broken = page.locator("#taskList > li").nth(2)
            editor_broken = card_broken.locator("[data-task-editor]")
            await card_broken.locator("[data-task-edit]").click()
            await editor_broken.wait_for(state="visible")
            await editor_broken.locator("[data-task-editor-submit]").click()
            assert await editor_broken.is_visible()
            assert await editor_broken.get_attribute(
                "data-submitting"
            ) == "false"
            events = await page.evaluate(
                "() => window.__analyticsRecorder.events.map("
                "event => ({ ...event }))"
            )
            assert events[-2:] == [
                {"event": "editor_submitted", "taskType": "missing_broken"},
                {"event": "editor_failed", "taskType": "missing_broken"},
            ]
            await editor_broken.locator(
                "[data-task-editor-cancel]"
            ).click()
            await editor_broken.wait_for(state="hidden")
            await page.wait_for_function(
                "!new URLSearchParams(window.location.search).has('editor')"
            )
            events = await page.evaluate(
                "() => window.__analyticsRecorder.events.map("
                "event => ({ ...event }))"
            )
            assert events[-1] == {
                "event": "editor_cancelled",
                "taskType": "missing_broken",
            }
            assert all(
                set(event) == {"event", "taskType"}
                for event in events
            )

            registry_contract = await page.evaluate("""() => {
                const analytics = window.ScoutEditAnalytics;
                const expectedEvents = [
                    "editor_opened",
                    "editor_cancelled",
                    "editor_submitted",
                    "editor_succeeded",
                    "editor_already_resolved",
                    "editor_conflicted",
                    "editor_failed"
                ];
                const taskTypes = [
                    "missing_birthdate",
                    "missing_genre",
                    "missing_description",
                    "missing_reference",
                    "missing_official_website",
                    "missing_place_of_birth"
                ];
                window.__analyticsRecorder.clear();
                const recorded = analytics.EVENTS.map((eventName, index) => {
                    const taskType = taskTypes[index % taskTypes.length];
                    return analytics.recordEvent(eventName, taskType);
                });
                const stored = window.__analyticsRecorder.events.map(
                    event => ({ ...event })
                );
                const extraArguments = analytics.recordEvent(
                    "editor_opened",
                    "missing_genre",
                    { label: "Secret extra value", username: "EditorOne" }
                );
                const invalid = [
                    analytics.recordEvent("unknown_event", "missing_birthdate"),
                    analytics.recordEvent("editor_opened", "free text value"),
                    analytics.buildEventPayload("editor_opened", "EditorOne"),
                    analytics.buildEventPayload(
                        "editor_opened",
                        "missing_birthdate<script>"
                    )
                ];
                return {
                    events: analytics.EVENTS,
                    expectedEvents: expectedEvents,
                    recorded: recorded,
                    stored: stored,
                    extraArguments: extraArguments,
                    invalid: invalid
                };
            }""")
            assert registry_contract["events"] == (
                registry_contract["expectedEvents"]
            )
            assert registry_contract["invalid"] == [None, None, None, None]
            assert registry_contract["extraArguments"] == {
                "event": "editor_opened",
                "taskType": "missing_genre",
            }
            assert registry_contract["recorded"] == registry_contract["stored"]
            assert len(registry_contract["stored"]) == 7
            assert all(
                set(event) == {"event", "taskType"}
                for event in registry_contract["stored"]
            )
            assert all(
                event["taskType"] in {
                    "missing_birthdate",
                    "missing_genre",
                    "missing_description",
                    "missing_reference",
                    "missing_official_website",
                    "missing_place_of_birth",
                }
                for event in registry_contract["stored"]
            )
            assert analytics_requests == []
            assert page_errors == []
        finally:
            await browser.close()


def test_browser_smoke_inline_edit_funnel_analytics(live_server):
    _run_browser_scenario(_inline_edit_funnel_analytics_flow, live_server)


async def _duplicate_submit_request_flow(base_url):
    task = _task_payload(
        qid="Q42",
        label="Example Musician",
        task_type="missing_birthdate",
        difficulty="beginner",
    )
    payload = _response_payload([task], total=1)
    edit_requests = []

    async def mock_finder(route):
        await route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(payload),
        )

    async def mock_edit(route):
        request = route.request
        try:
            body = request.post_data_json
        except Exception:
            body = None
        edit_requests.append({
            "method": request.method,
            "headers": request.headers,
            "json": body,
        })
        await route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps({"status": "saved"}),
        )

    async with playwright_api.async_playwright() as playwright:
        browser = await _launch_browser(playwright)
        try:
            page = await browser.new_page(viewport={"width": 1280, "height": 900})
            page_errors = []
            page.on("pageerror", lambda error: page_errors.append(str(error)))
            await page.route(re.compile(r".*/api/tasks/\?.*"), mock_finder)
            await page.route(re.compile(r".*/api/tasks/edits$"), mock_edit)
            await page.goto(base_url, wait_until="domcontentloaded")
            await page.wait_for_function(
                "document.querySelector('#country').options.length > 0"
            )
            csrf_token = await page.evaluate(
                "() => document.querySelector("
                "'meta[name=\"csrf-token\"]').content"
            )
            assert csrf_token
            await page.select_option("#type", "any")
            await page.click("#findBtn")
            await page.wait_for_selector("#taskList > li")

            card = page.locator("#taskList > li").first
            editor = card.locator("[data-task-editor]")
            await card.locator("[data-task-edit]").click()
            await editor.wait_for(state="visible")
            await editor.locator('input[name="label"]').fill(
                "Rapid Save Label"
            )
            await page.evaluate("""() => {
                const form = document.querySelector(
                    "#taskList [data-task-editor-form]"
                );
                form.dispatchEvent(new Event("submit", {
                    bubbles: true,
                    cancelable: true
                }));
                form.dispatchEvent(new Event("submit", {
                    bubbles: true,
                    cancelable: true
                }));
            }""")
            await editor.wait_for(state="hidden")
            await page.wait_for_function(
                "!new URLSearchParams(window.location.search).has('editor')"
            )
            for _ in range(20):
                if edit_requests:
                    break
                await page.wait_for_timeout(50)
            await page.wait_for_timeout(150)

            assert len(edit_requests) == 1
            sent = edit_requests[0]
            assert sent["method"] == "POST"
            assert sent["headers"].get("x-csrf-token") == csrf_token
            assert sent["json"]["qid"] == "Q42"
            assert sent["json"]["taskType"] == "missing_birthdate"
            assert sent["json"]["changes"]["label"] == "Rapid Save Label"
            assert await page.locator(
                "[data-task-editor-status]"
            ).inner_text() == "Date of birth task guidance saved for Q42."
            assert page_errors == []
        finally:
            await browser.close()


def test_browser_smoke_inline_edit_duplicate_submit_guard(live_server):
    _run_browser_scenario(_duplicate_submit_request_flow, live_server)


async def _feature_flag_disabled_flow(base_url):
    task = _task_payload()
    payload = _response_payload([task], total=1)

    async def mock_finder(route):
        await route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(payload),
        )

    async with playwright_api.async_playwright() as playwright:
        browser = await _launch_browser(playwright)
        try:
            page = await browser.new_page(viewport={"width": 1280, "height": 900})
            page_errors = []
            page.on("pageerror", lambda error: page_errors.append(str(error)))
            await page.route(re.compile(r".*/api/tasks/\?.*"), mock_finder)
            await page.goto(base_url, wait_until="domcontentloaded")
            await page.wait_for_function(
                "document.querySelector('#country').options.length > 0"
            )
            assert await page.get_attribute(
                "body", "data-inline-editing-enabled"
            ) == "false"
            await page.select_option("#type", "any")
            await page.click("#findBtn")
            await page.wait_for_selector("#taskList > li")

            assert await page.locator(
                "#taskList [data-task-edit]"
            ).count() == 0
            assert await page.locator("#taskList .task-edit").count() == 0
            assert await page.locator("#taskList .task-title").is_visible()

            await page.goto(
                f"{base_url}/tasks/Q42/missing_birthdate"
                "?label=Example%20Musician",
                wait_until="domcontentloaded",
            )
            assert await page.get_attribute(
                "body", "data-inline-editing-enabled"
            ) == "false"
            assert await page.locator("[data-task-detail-edit]").count() == 0
            assert await page.locator("[data-task-edit]").count() == 0
            assert await page.locator(
                "#taskDetailEditorMount [data-task-editor]"
            ).count() == 0
            assert await page.locator(
                ".task-detail-edit-link"
            ).is_visible()
            assert page_errors == []
        finally:
            await browser.close()


def test_browser_smoke_inline_editing_feature_flag_disabled(
    live_server_editing_disabled,
):
    _run_browser_scenario(
        _feature_flag_disabled_flow,
        live_server_editing_disabled,
    )


async def _payload_builder_unit_flow(base_url):
    async with playwright_api.async_playwright() as playwright:
        browser = await _launch_browser(playwright)
        try:
            page = await browser.new_page(viewport={"width": 1280, "height": 900})
            page_errors = []
            page.on("pageerror", lambda error: page_errors.append(str(error)))
            await page.goto(base_url, wait_until="domcontentloaded")
            contracts = await page.evaluate("""() => {
                const api = window.ScoutTaskEditor;
                const taskTypes = [
                    "missing_birthdate",
                    "missing_genre",
                    "missing_description",
                    "missing_reference",
                    "missing_official_website",
                    "missing_place_of_birth"
                ];
                const baseTask = {
                    qid: "Q42",
                    taskType: "missing_birthdate",
                    label: "Old Label",
                    action: "Old action",
                    hint: "Old hint"
                };
                const baseValues = {
                    label: "Updated label",
                    action: "Updated action",
                    hint: "Updated hint"
                };
                const results = {};
                taskTypes.forEach(type => {
                    const entry = api.getTaskTypeEditor(type);
                    const task = { ...baseTask, taskType: type };
                    if (type === "missing_description") {
                        task.language = "fr";
                    }
                    const values = { ...baseValues };
                    if (type === "missing_genre") values.genre = "  Afrobeats  ";
                    if (type === "missing_reference") {
                        values.statement = "Q401$statement-1";
                    }
                    const payload = entry.buildPayload(task, values);
                    results[type] = {
                        taskType: payload.taskType,
                        label: payload.label,
                        action: payload.action,
                        hint: payload.hint,
                        genre: payload.genre,
                        language: payload.language,
                        statementId: payload.statementId,
                        hasGenres: Object.prototype.hasOwnProperty.call(
                            payload,
                            "genres"
                        ),
                        message: entry.successMessage({
                            qid: "Q42",
                            taskType: type
                        }),
                        fields: entry.form.fields.map(field => field.name),
                        required: entry.form.fields
                            .filter(field => field.required)
                            .map(field => field.name)
                    };
                });
                const genreEntry = api.getTaskTypeEditor("missing_genre");
                const genreTask = {
                    ...baseTask,
                    taskType: "missing_genre"
                };
                const genreEmpty = genreEntry.buildPayload(
                    genreTask,
                    { ...baseValues, genre: "   " }
                ).genre;
                const genreArray = genreEntry.buildPayload(
                    genreTask,
                    { ...baseValues, genre: ["Afrobeats", "Highlife"] }
                ).genre;
                const descriptionEntry = api.getTaskTypeEditor(
                    "missing_description"
                );
                const descriptionTask = {
                    ...baseTask,
                    taskType: "missing_description"
                };
                const descriptionAbsent = descriptionEntry.buildPayload(
                    descriptionTask,
                    baseValues
                ).language;
                const descriptionZh = descriptionEntry.buildPayload(
                    { ...descriptionTask, language: "zh-hans" },
                    baseValues
                ).language;
                const birthdateFallback = api.getTaskTypeEditor(
                    "missing_birthdate"
                ).buildPayload(
                    {
                        ...baseTask,
                        taskType: "missing_birthdate",
                        action: "Fallback action"
                    },
                    { label: "", action: "", hint: "" }
                );
                const referenceEntry = api.getTaskTypeEditor(
                    "missing_reference"
                );
                const referenceNoStatement = referenceEntry.buildPayload(
                    { ...baseTask, taskType: "missing_reference" },
                    baseValues
                ).statementId;
                return {
                    results: results,
                    genreEmpty: genreEmpty,
                    genreArray: genreArray,
                    descriptionAbsent: descriptionAbsent,
                    descriptionZh: descriptionZh,
                    birthdateFallback: {
                        label: birthdateFallback.label,
                        action: birthdateFallback.action,
                        hint: birthdateFallback.hint
                    },
                    referenceNoStatement: referenceNoStatement
                };
            }""")

            results = contracts["results"]
            assert set(results) == {
                "missing_birthdate",
                "missing_genre",
                "missing_description",
                "missing_reference",
                "missing_official_website",
                "missing_place_of_birth",
            }
            assert len({
                result["message"] for result in results.values()
            }) == len(results)
            for task_type, payload in results.items():
                assert payload["taskType"] == task_type
                assert payload["label"] == "Updated label"
                assert payload["action"] == "Updated action"
                assert payload["hint"] == "Updated hint"
                assert payload["message"]
            assert "genre" in results["missing_genre"]["fields"]
            assert {"label", "action", "genre"} <= set(
                results["missing_genre"]["required"]
            )
            assert results["missing_genre"]["genre"] == "Afrobeats"
            assert results["missing_genre"]["hasGenres"] is False
            assert contracts["genreEmpty"] is None
            assert contracts["genreArray"] is None
            assert "language" in results["missing_description"]["fields"]
            assert results["missing_description"]["language"] == "fr"
            assert contracts["descriptionAbsent"] is None
            assert contracts["descriptionZh"] == "zh-hans"
            assert results["missing_reference"]["statementId"] == (
                "Q401$statement-1"
            )
            assert {"label", "action", "statement"} <= set(
                results["missing_reference"]["required"]
            )
            assert contracts["referenceNoStatement"] is None
            assert contracts["birthdateFallback"] == {
                "label": "Q42",
                "action": "Fallback action",
                "hint": None,
            }
            assert page_errors == []
        finally:
            await browser.close()


def test_browser_smoke_inline_edit_payload_builder_contracts(live_server):
    _run_browser_scenario(_payload_builder_unit_flow, live_server)


async def _inline_edit_end_to_end_flow(base_url):
    tasks = [
        _task_payload(
            qid="Q1001",
            label="End to End Task",
            task_type="missing_birthdate",
            message="Missing date of birth",
            action="Original action",
            property_label="Date of Birth (P569)",
            difficulty="beginner",
            hint="Original hint.",
        ),
        _task_payload(
            qid="Q1002",
            label="Other Task",
            task_type="missing_genre",
            message="Missing music genre",
            action="Add a genre",
            property_label="Genre (P136)",
            difficulty="intermediate",
            hint="Check music sources.",
        ),
    ]
    finder_requests = []
    edit_requests = []

    async def mock_finder(route):
        parsed = urllib.parse.urlparse(route.request.url)
        params = urllib.parse.parse_qs(parsed.query)
        finder_requests.append(params)
        selected = [
            task for task in tasks
            if params.get("type", ["any"])[0] in ("any", task["taskType"])
            and (
                not params.get("difficulty")
                or params["difficulty"][0] == task["difficulty"]
            )
        ]
        await route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(_response_payload(selected, total=len(selected))),
        )

    async def mock_edit(route):
        edit_requests.append({
            "headers": route.request.headers,
            "json": route.request.post_data_json,
        })
        await route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps({"status": "saved"}),
        )

    async with playwright_api.async_playwright() as playwright:
        browser = await _launch_browser(playwright)
        try:
            page = await browser.new_page(viewport={"width": 1280, "height": 900})
            page_errors = []
            page.on("pageerror", lambda error: page_errors.append(str(error)))
            await page.route(re.compile(r".*/api/tasks/\?.*"), mock_finder)
            await page.route(re.compile(r".*/api/tasks/edits$"), mock_edit)
            await page.goto(base_url, wait_until="domcontentloaded")
            await page.wait_for_function(
                "document.querySelector('#country').options.length > 0"
            )
            await page.evaluate("""() => {
                const analytics = window.ScoutEditAnalytics;
                window.__analyticsRecorder = (
                    analytics.createFakeEditEventRecorder()
                );
                analytics.setEditEventRecorder(window.__analyticsRecorder);
            }""")
            await page.select_option("#topic", "musicians")
            await page.select_option("#type", "missing_birthdate")
            await page.select_option("#difficulty", "beginner")
            await page.select_option("#sort", "title")
            await page.click("#findBtn")
            await page.wait_for_selector("#taskList > li")
            assert finder_requests[-1]["type"] == ["missing_birthdate"]
            assert finder_requests[-1]["difficulty"] == ["beginner"]
            assert finder_requests[-1]["sort"] == ["title"]
            assert await page.locator("#taskList > li").count() == 1

            filters_before = {
                selector: await page.input_value(selector)
                for selector in (
                    "#country", "#topic", "#type", "#difficulty", "#sort"
                )
            }
            csrf_token = await page.evaluate(
                "() => document.querySelector("
                "'meta[name=\"csrf-token\"]').content"
            )
            card = page.locator("#taskList > li").first
            editor = card.locator("[data-task-editor]")
            await card.locator("[data-task-edit]").click()
            await editor.wait_for(state="visible")
            await editor.locator('input[name="label"]').fill(
                "Updated E2E Task"
            )
            await editor.locator('textarea[name="action"]').fill(
                "Updated action for E2E"
            )
            await editor.locator('textarea[name="hint"]').fill(
                "Updated hint for E2E"
            )
            await editor.locator("[data-task-editor-submit]").click()
            await editor.wait_for(state="hidden")
            await page.wait_for_function(
                "!new URLSearchParams(window.location.search).has('editor')"
            )

            assert urllib.parse.urlparse(page.url).path == "/"
            assert "editor=" not in page.url
            assert {
                selector: await page.input_value(selector)
                for selector in (
                    "#country", "#topic", "#type", "#difficulty", "#sort"
                )
            } == filters_before
            assert await page.is_visible("#resultsBar")
            assert await page.inner_text("#taskCount") == "1 task"
            assert await card.locator(".task-title").inner_text() == (
                "Updated E2E Task"
            )
            status = page.locator("[data-task-editor-status]")
            assert await status.is_visible()
            assert await status.inner_text() == (
                "Date of birth task guidance saved for Q1001."
            )
            assert len(edit_requests) == 1
            sent = edit_requests[0]
            assert sent["headers"].get("x-csrf-token") == csrf_token
            assert sent["json"]["qid"] == "Q1001"
            assert sent["json"]["taskType"] == "missing_birthdate"
            assert sent["json"]["expectedLabel"] == "End to End Task"
            assert sent["json"]["changes"] == {
                "label": "Updated E2E Task",
                "action": "Updated action for E2E",
                "hint": "Updated hint for E2E",
            }
            recorded = await page.evaluate(
                "() => window.__analyticsRecorder.events.map("
                "event => ({ ...event }))"
            )
            assert recorded == [
                {"event": "editor_opened", "taskType": "missing_birthdate"},
                {"event": "editor_submitted", "taskType": "missing_birthdate"},
                {"event": "editor_succeeded", "taskType": "missing_birthdate"},
            ]
            assert page_errors == []
        finally:
            await browser.close()


def test_browser_smoke_inline_edit_end_to_end_filter_and_save(live_server):
    _run_browser_scenario(_inline_edit_end_to_end_flow, live_server)


async def _inline_edit_cancellation_flow(base_url):
    task = _task_payload(
        qid="Q1101",
        label="Cancel Task",
        task_type="missing_birthdate",
        difficulty="beginner",
    )
    payload = _response_payload([task], total=1)
    edit_requests = []

    async def mock_finder(route):
        await route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(payload),
        )

    async def mock_edit(route):
        edit_requests.append(route.request.url)
        await route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps({"status": "saved"}),
        )

    async with playwright_api.async_playwright() as playwright:
        browser = await _launch_browser(playwright)
        try:
            page = await browser.new_page(viewport={"width": 1280, "height": 900})
            page_errors = []
            page.on("pageerror", lambda error: page_errors.append(str(error)))
            await page.route(re.compile(r".*/api/tasks/\?.*"), mock_finder)
            await page.route(re.compile(r".*/api/tasks/edits$"), mock_edit)
            await page.goto(base_url, wait_until="domcontentloaded")
            await page.wait_for_function(
                "document.querySelector('#country').options.length > 0"
            )
            await page.evaluate("""() => {
                const analytics = window.ScoutEditAnalytics;
                window.__analyticsRecorder = (
                    analytics.createFakeEditEventRecorder()
                );
                analytics.setEditEventRecorder(window.__analyticsRecorder);
            }""")
            await page.select_option("#type", "missing_birthdate")
            await page.click("#findBtn")
            await page.wait_for_selector("#taskList > li")
            filters_before = {
                selector: await page.input_value(selector)
                for selector in ("#country", "#topic", "#type")
            }
            card = page.locator("#taskList > li").first
            editor = card.locator("[data-task-editor]")
            await card.locator("[data-task-edit]").click()
            await editor.wait_for(state="visible")
            await editor.locator('input[name="label"]').fill(
                "Unsaved cancellation label"
            )
            await editor.locator("[data-task-editor-cancel]").click()
            overlay = page.locator("[data-task-discard-overlay]")
            await overlay.wait_for(state="visible")
            await overlay.locator("[data-task-discard-confirm]").click()
            await overlay.wait_for(state="hidden")
            await editor.wait_for(state="hidden")
            await page.wait_for_function(
                "!new URLSearchParams(window.location.search).has('editor')"
            )

            await page.wait_for_timeout(150)
            assert edit_requests == []
            assert urllib.parse.urlparse(page.url).path == "/"
            assert await card.locator(".task-title").inner_text() == (
                "Cancel Task"
            )
            assert await page.is_visible("#resultsBar")
            assert await page.inner_text("#taskCount") == "1 task"
            assert {
                selector: await page.input_value(selector)
                for selector in ("#country", "#topic", "#type")
            } == filters_before
            recorded = await page.evaluate(
                "() => window.__analyticsRecorder.events.map("
                "event => ({ ...event }))"
            )
            assert recorded == [
                {"event": "editor_opened", "taskType": "missing_birthdate"},
                {"event": "editor_cancelled", "taskType": "missing_birthdate"},
            ]
            assert page_errors == []
        finally:
            await browser.close()


def test_browser_smoke_inline_edit_cancellation_preserves_results(live_server):
    _run_browser_scenario(_inline_edit_cancellation_flow, live_server)


async def _server_error_mapping_flow(base_url):
    task = _task_payload(
        qid="Q1201",
        label="Error Mapping Task",
        task_type="missing_genre",
        message="Missing music genre",
        action="Add a genre",
        property_label="Genre (P136)",
        difficulty="intermediate",
        hint="Check music sources.",
    )
    payload = _response_payload([task], total=1)
    mode = {"value": "validation"}

    async def mock_finder(route):
        await route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(payload),
        )

    async def mock_edit(route):
        current = mode["value"]
        if current == "validation":
            await route.fulfill(
                status=400,
                content_type="application/json",
                body=json.dumps({
                    "error": "RAW_SERVER_VALIDATION_ERROR",
                    "code": "validation_error",
                    "outcome": "not_applied",
                    "retryable": True,
                    "fieldErrors": {
                        "label": "RAW_FIELD_LABEL_ERROR",
                        "genre": "RAW_FIELD_GENRE_ERROR",
                    },
                    "fieldErrorCodes": {
                        "label": "label_required",
                        "genre": "genre_required",
                    },
                }),
            )
        elif current == "conflict":
            await route.fulfill(
                status=409,
                content_type="application/json",
                body=json.dumps({
                    "error": "RAW_SERVER_CONFLICT_ERROR",
                    "code": "conflict",
                    "outcome": "not_applied",
                    "retryable": False,
                }),
            )
        elif current == "upstream":
            await route.fulfill(
                status=502,
                content_type="application/json",
                body=json.dumps({
                    "error": "RAW_SERVER_UPSTREAM_ERROR",
                    "code": "upstream_failure",
                    "outcome": "not_applied",
                    "retryable": True,
                }),
            )
        else:
            await route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps({"status": "saved"}),
            )

    async with playwright_api.async_playwright() as playwright:
        browser = await _launch_browser(playwright)
        try:
            page = await browser.new_page(viewport={"width": 1280, "height": 900})
            page_errors = []
            page.on("pageerror", lambda error: page_errors.append(str(error)))
            await page.route(re.compile(r".*/api/tasks/\?.*"), mock_finder)
            await page.route(re.compile(r".*/api/tasks/edits$"), mock_edit)
            await page.goto(base_url, wait_until="domcontentloaded")
            await page.wait_for_function(
                "document.querySelector('#country').options.length > 0"
            )
            await page.evaluate("""() => {
                const analytics = window.ScoutEditAnalytics;
                window.__analyticsRecorder = (
                    analytics.createFakeEditEventRecorder()
                );
                analytics.setEditEventRecorder(window.__analyticsRecorder);
            }""")
            await page.select_option("#type", "missing_genre")
            await page.click("#findBtn")
            await page.wait_for_selector("#taskList > li")
            filters_before = {
                selector: await page.input_value(selector)
                for selector in ("#country", "#topic", "#type")
            }
            card = page.locator("#taskList > li").first
            editor = card.locator("[data-task-editor]")
            await card.locator("[data-task-edit]").click()
            await editor.wait_for(state="visible")
            label_input = editor.locator('input[name="label"]')
            genre_input = editor.locator('input[name="genre"]')
            await label_input.fill("Updated Genre Task")
            await genre_input.fill("Jazz")
            submit_button = editor.locator("[data-task-editor-submit]")
            validation = editor.locator("[data-task-editor-validation]")
            form_error = editor.locator("[data-task-editor-form-error]")
            label_field = editor.locator('[data-task-editor-field="label"]')
            genre_field = editor.locator('[data-task-editor-field="genre"]')

            # Server validation errors map to the corresponding fields.
            await submit_button.click()
            await validation.wait_for(state="visible")
            summary = await validation.inner_text()
            assert "Task label is required." in summary
            assert "Enter one genre value." in summary
            assert await label_field.locator(
                "[data-field-error]"
            ).inner_text() == "Task label is required."
            assert await genre_field.locator(
                "[data-field-error]"
            ).inner_text() == "Enter one genre value."
            editor_text = await editor.inner_text()
            assert "RAW_SERVER_VALIDATION_ERROR" not in editor_text
            assert "RAW_FIELD_LABEL_ERROR" not in editor_text
            assert "RAW_FIELD_GENRE_ERROR" not in editor_text
            assert await label_input.get_attribute("aria-invalid") == "true"
            assert await genre_input.get_attribute("aria-invalid") == "true"
            assert await form_error.is_hidden()
            assert await editor.is_visible()
            assert await editor.get_attribute("data-submitting") == "false"
            assert await submit_button.inner_text() == "Save changes"
            assert not await submit_button.is_disabled()
            assert await card.locator(".task-title").inner_text() == (
                "Error Mapping Task"
            )
            assert await page.is_visible("#resultsBar")

            # Conflict surfaces a general alert and keeps the editor open.
            mode["value"] = "conflict"
            await submit_button.click()
            await form_error.wait_for(state="visible")
            conflict_text = await form_error.inner_text()
            assert "changed since you opened it" in conflict_text
            assert "RAW_SERVER_CONFLICT_ERROR" not in conflict_text
            assert await validation.is_hidden()
            assert await label_field.locator("[data-field-error]").is_hidden()
            assert await label_input.get_attribute("aria-invalid") is None
            assert await genre_input.get_attribute("aria-invalid") is None
            assert await editor.is_visible()
            assert await editor.get_attribute("data-submitting") == "false"
            assert not await submit_button.is_disabled()
            assert await card.locator(".task-title").inner_text() == (
                "Error Mapping Task"
            )
            assert {
                selector: await page.input_value(selector)
                for selector in ("#country", "#topic", "#type")
            } == filters_before
            events = await page.evaluate(
                "() => window.__analyticsRecorder.events.map("
                "event => ({ ...event }))"
            )
            assert events[-2:] == [
                {"event": "editor_submitted", "taskType": "missing_genre"},
                {"event": "editor_conflicted", "taskType": "missing_genre"},
            ]

            # Upstream failures surface a general alert and can be retried.
            mode["value"] = "upstream"
            await submit_button.click()
            await page.wait_for_function(
                "document.querySelector("
                "'[data-task-editor-form-error]').textContent"
                ".includes('upstream service is unavailable')"
            )
            upstream_text = await form_error.inner_text()
            assert "upstream service is unavailable" in upstream_text
            assert "RAW_SERVER_UPSTREAM_ERROR" not in upstream_text
            assert await editor.is_visible()
            assert await editor.get_attribute("data-submitting") == "false"
            assert not await submit_button.is_disabled()
            events = await page.evaluate(
                "() => window.__analyticsRecorder.events.map("
                "event => ({ ...event }))"
            )
            assert events[-2:] == [
                {"event": "editor_submitted", "taskType": "missing_genre"},
                {"event": "editor_failed", "taskType": "missing_genre"},
            ]

            # A successful retry closes the editor and stays on results.
            mode["value"] = "success"
            await submit_button.click()
            await editor.wait_for(state="hidden")
            await page.wait_for_function(
                "!new URLSearchParams(window.location.search).has('editor')"
            )
            assert urllib.parse.urlparse(page.url).path == "/"
            assert await card.locator(".task-title").inner_text() == (
                "Updated Genre Task"
            )
            assert await page.inner_text("#taskCount") == "1 task"
            assert await page.is_visible("#resultsBar")
            assert {
                selector: await page.input_value(selector)
                for selector in ("#country", "#topic", "#type")
            } == filters_before
            status = page.locator("[data-task-editor-status]")
            assert await status.is_visible()
            assert await status.inner_text() == (
                "Genre task guidance saved for Q1201."
            )
            events = await page.evaluate(
                "() => window.__analyticsRecorder.events.map("
                "event => ({ ...event }))"
            )
            assert events[-2:] == [
                {"event": "editor_submitted", "taskType": "missing_genre"},
                {"event": "editor_succeeded", "taskType": "missing_genre"},
            ]
            assert page_errors == []
        finally:
            await browser.close()


def test_browser_smoke_inline_edit_server_error_mapping(live_server):
    _run_browser_scenario(_server_error_mapping_flow, live_server)


async def _editor_accessibility_flow(base_url):
    task = _task_payload(
        qid="Q1301",
        label="Accessibility Task",
        task_type="missing_birthdate",
        action="Original action",
        hint="Original hint.",
        difficulty="beginner",
    )
    payload = _response_payload([task], total=1)
    mode = {"value": "conflict"}
    request_started = asyncio.Event()
    release = asyncio.Event()
    edit_requests = []

    async def mock_finder(route):
        await route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(payload),
        )

    async def mock_edit(route):
        edit_requests.append(route.request.post_data_json)
        if mode["value"] == "conflict":
            await route.fulfill(
                status=409,
                content_type="application/json",
                body=json.dumps({
                    "error": (
                        "This task changed since you opened it. Review the "
                        "latest values and try again."
                    ),
                    "code": "conflict",
                }),
            )
        elif mode["value"] == "delay_success":
            request_started.set()
            await release.wait()
            await route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps({"status": "saved"}),
            )
        else:
            await route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps({"status": "saved"}),
            )

    async with playwright_api.async_playwright() as playwright:
        browser = await _launch_browser(playwright)
        try:
            page = await browser.new_page(viewport={"width": 1280, "height": 900})
            page_errors = []
            page.on("pageerror", lambda error: page_errors.append(str(error)))
            await page.route(re.compile(r".*/api/tasks/\?.*"), mock_finder)
            await page.route(re.compile(r".*/api/tasks/edits$"), mock_edit)
            await page.goto(base_url, wait_until="domcontentloaded")
            await page.wait_for_function(
                "document.querySelector('#country').options.length > 0"
            )
            await page.evaluate("""() => {
                const analytics = window.ScoutEditAnalytics;
                analytics.setEditEventRecorder(
                    analytics.createFakeEditEventRecorder()
                );
            }""")
            status = page.locator("[data-task-editor-status]")
            assert await status.count() == 1
            assert await status.get_attribute("role") == "status"
            assert await status.get_attribute("aria-live") == "polite"
            assert await status.get_attribute("aria-atomic") == "true"
            assert not await status.is_visible()

            await page.select_option("#type", "any")
            await page.click("#findBtn")
            await page.wait_for_selector("#taskList > li")
            card = page.locator("#taskList > li").first
            trigger = card.locator("[data-task-edit]")
            editor = card.locator("[data-task-editor]")
            await trigger.click()
            await editor.wait_for(state="visible")

            assert await editor.get_attribute("role") == "region"
            assert await editor.get_attribute("tabindex") == "-1"
            assert await trigger.get_attribute("aria-expanded") == "true"
            assert await trigger.get_attribute("aria-controls") == (
                await editor.get_attribute("id")
            )
            heading = editor.locator(".task-editor-heading")
            heading_id = await heading.get_attribute("id")
            context = editor.locator('[id$="-context"]')
            context_id = await context.get_attribute("id")
            meta_id = await editor.locator(".task-editor-meta").get_attribute(
                "id"
            )
            assert await editor.get_attribute("aria-labelledby") == (
                f"{heading_id} {context_id}"
            )
            assert await editor.get_attribute("aria-describedby") == meta_id
            assert await context.inner_text() == "for Accessibility Task"
            assert await page.get_by_role(
                "region",
                name="Edit task: missing_birthdate for Accessibility Task",
            ).count() == 1
            assert await page.evaluate("""() => {
                const active = document.activeElement;
                return Boolean(
                    active &&
                    active.matches(
                        '#taskList [data-task-editor]:not([hidden]) ' +
                        'input[name="label"]'
                    )
                );
            }""")

            controls = await editor.evaluate("""el => Array.from(
                el.querySelectorAll("input, textarea, select")
            ).map(control => ({
                name: control.name,
                id: control.id,
                labels: Array.from(control.labels || []).map(
                    label => label.textContent.trim()
                ),
                required: control.getAttribute("aria-required"),
                describedBy: control.getAttribute("aria-describedby") || "",
                helpExists: Boolean(
                    document.getElementById(control.id + "-help")
                ),
                errorExists: Boolean(
                    document.getElementById(control.id + "-error")
                ),
                errorRole: (
                    document.getElementById(control.id + "-error") || {}
                ).getAttribute
                    ? document.getElementById(
                        control.id + "-error"
                    ).getAttribute("role")
                    : null
            }))""")
            by_name = {item["name"]: item for item in controls}
            assert set(by_name) == {"label", "action", "hint"}
            for item in controls:
                assert item["labels"], item
                assert item["describedBy"], item
                assert f"{item['id']}-help" in item["describedBy"]
                assert f"{item['id']}-error" in item["describedBy"]
                assert item["helpExists"] is True
                assert item["errorExists"] is True
                assert item["errorRole"] == "alert"
            assert by_name["label"]["required"] == "true"
            assert by_name["action"]["required"] == "true"
            assert by_name["hint"]["required"] is None
            assert "Task label" in by_name["label"]["labels"][0]

            label_input = editor.locator('input[name="label"]')
            action_input = editor.locator('textarea[name="action"]')
            validation = editor.locator("[data-task-editor-validation]")
            await label_input.fill("")
            await action_input.fill("")
            await editor.locator("[data-task-editor-submit]").click()
            await validation.wait_for(state="visible")
            assert await validation.get_attribute("role") == "alert"
            assert await validation.get_attribute("aria-live") == "assertive"
            assert await validation.get_attribute("aria-atomic") == "true"
            assert await page.evaluate(
                "() => document.activeElement === document.querySelector("
                "'#taskList [data-task-editor]:not([hidden]) "
                "[data-task-editor-validation]')"
            )
            summary = await validation.inner_text()
            assert "Task label is required." in summary
            assert "What to do is required." in summary
            label_error_id = await label_input.get_attribute(
                "aria-errormessage"
            )
            assert label_error_id == (
                f"{await label_input.get_attribute('id')}-error"
            )
            assert await label_input.get_attribute("aria-invalid") == "true"
            assert await action_input.get_attribute("aria-invalid") == "true"
            label_error = editor.locator(f"#{label_error_id}")
            assert await label_error.is_visible()
            assert await label_error.get_attribute("role") == "alert"
            assert await label_error.get_attribute("aria-atomic") == "true"
            assert await label_error.inner_text() == "Task label is required."

            await label_input.fill("Accessible Task Updated")
            assert await label_input.get_attribute("aria-invalid") is None
            assert await label_input.get_attribute("aria-errormessage") is None
            await action_input.fill("Updated accessible action")
            await validation.wait_for(state="hidden")

            mode["value"] = "conflict"
            await editor.locator("[data-task-editor-submit]").click()
            form_error = editor.locator("[data-task-editor-form-error]")
            await form_error.wait_for(state="visible")
            assert await form_error.get_attribute("role") == "alert"
            assert await form_error.get_attribute("aria-live") == "assertive"
            assert await form_error.get_attribute("aria-atomic") == "true"
            assert await page.evaluate(
                "() => document.activeElement === document.querySelector("
                "'#taskList [data-task-editor]:not([hidden]) "
                "[data-task-editor-form-error]')"
            )
            assert "changed since you opened it" in await form_error.inner_text()
            assert await validation.is_hidden()
            assert await editor.is_visible()
            assert await editor.get_attribute("data-submitting") == "false"
            assert not await status.is_visible()

            # Discard confirmation keeps focus trapped and returns focus on continue.
            await label_input.focus()
            await page.keyboard.press("Escape")
            overlay = page.locator("[data-task-discard-overlay]")
            await overlay.wait_for(state="visible")
            dialog = overlay.locator('[role="alertdialog"]')
            assert await dialog.get_attribute("aria-modal") == "true"
            continue_button = overlay.locator(
                "[data-task-discard-continue]"
            )
            discard_button = overlay.locator("[data-task-discard-confirm]")
            assert await page.evaluate(
                "() => document.activeElement === document.querySelector("
                "'[data-task-discard-continue]')"
            )
            await page.keyboard.press("Tab")
            assert await page.evaluate(
                "() => document.activeElement === document.querySelector("
                "'[data-task-discard-confirm]')"
            )
            await page.keyboard.press("Tab")
            assert await page.evaluate(
                "() => document.activeElement === document.querySelector("
                "'[data-task-discard-continue]')"
            )
            await page.keyboard.press("Shift+Tab")
            assert await page.evaluate(
                "() => document.activeElement === document.querySelector("
                "'[data-task-discard-confirm]')"
            )
            await page.keyboard.press("Escape")
            await overlay.wait_for(state="hidden")
            assert await editor.is_visible()
            assert await page.evaluate(
                "() => document.activeElement === document.querySelector("
                "'#taskList [data-task-editor]:not([hidden]) "
                "input[name=\"label\"]')"
            )

            # Cancelling/discarding closes the editor and restores focus to the
            # originating Edit button inside the task card.
            await editor.locator("[data-task-editor-cancel]").click()
            await overlay.wait_for(state="visible")
            await discard_button.click()
            await overlay.wait_for(state="hidden")
            await editor.wait_for(state="hidden")
            await page.wait_for_function(
                "!new URLSearchParams(window.location.search).has('editor')"
            )
            assert await page.evaluate("""() => {
                const trigger = document.querySelector(
                    '#taskList > li [data-task-edit]'
                );
                return document.activeElement === trigger &&
                    trigger.closest('li') === trigger.closest('#taskList > li');
            }""")
            assert await trigger.get_attribute("aria-expanded") == "false"
            requests_after_cancel = len(edit_requests)

            # Saving keeps focus in the editor while pending, then announces
            # success and returns focus to the originating task card.
            await trigger.click()
            await editor.wait_for(state="visible")
            await label_input.fill("Saved Accessible Task")
            mode["value"] = "delay_success"
            await editor.locator("[data-task-editor-submit]").click()
            await asyncio.wait_for(request_started.wait(), timeout=5)
            submit_button = editor.locator("[data-task-editor-submit]")
            assert await submit_button.is_disabled()
            assert await submit_button.get_attribute("aria-busy") == "true"
            assert await editor.locator(
                "[data-task-editor-form]"
            ).get_attribute("aria-busy") == "true"
            assert await editor.evaluate(
                "el => el.contains(document.activeElement)"
            )
            assert await editor.evaluate(
                "el => document.activeElement !== document.body"
            )
            release.set()
            await editor.wait_for(state="hidden")
            await page.wait_for_function(
                "!new URLSearchParams(window.location.search).has('editor')"
            )
            assert await status.is_visible()
            assert await status.inner_text() == (
                "Date of birth task guidance saved for Q1301."
            )
            assert await status.get_attribute("role") == "status"
            assert await status.get_attribute("aria-live") == "polite"
            assert await status.get_attribute("aria-atomic") == "true"
            assert await page.evaluate("""() => {
                const trigger = document.querySelector(
                    '#taskList > li [data-task-edit]'
                );
                return document.activeElement === trigger;
            }""")
            assert await trigger.get_attribute("aria-expanded") == "false"
            assert await trigger.get_attribute("aria-label") == (
                "Edit task: missing_birthdate for Saved Accessible Task"
            )
            assert len(edit_requests) == requests_after_cancel + 1
            assert await card.locator(".task-title").inner_text() == (
                "Saved Accessible Task"
            )
            assert page_errors == []
        finally:
            release.set()
            await browser.close()


def test_browser_smoke_inline_editor_accessibility_and_focus(live_server):
    _run_browser_scenario(_editor_accessibility_flow, live_server)


async def _editor_loading_accessibility_flow(base_url):
    tasks = [
        _task_payload(
            qid="Q1401",
            label="Loading Accessibility Task",
            task_type="missing_reference",
            message="This item likely lacks references",
            action="Add a reference",
            property_label="Reference",
            difficulty="beginner",
        ),
        _task_payload(
            qid="Q1402",
            label="Unsupported Accessibility Task",
            task_type="missing_award",
            message="Unsupported task",
            action="Unsupported action",
            property_label="Award",
            difficulty="beginner",
        ),
    ]
    payload = _response_payload(tasks, total=2)
    entity_started = asyncio.Event()
    release_entity = asyncio.Event()

    async def mock_finder(route):
        await route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(payload),
        )

    async def mock_entity(route):
        entity_started.set()
        await release_entity.wait()
        await route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps({
                "qid": "Q1401",
                "entity": {
                    "id": "Q1401",
                    "claims": {
                        "P27": [{
                            "id": "Q1401$statement-1",
                            "mainsnak": {
                                "datavalue": {"value": {"id": "Q1033"}}
                            },
                            "references": [],
                        }]
                    },
                },
            }),
        )

    async with playwright_api.async_playwright() as playwright:
        browser = await _launch_browser(playwright)
        try:
            page = await browser.new_page(viewport={"width": 1280, "height": 900})
            page_errors = []
            page.on("pageerror", lambda error: page_errors.append(str(error)))
            await page.route(re.compile(r".*/api/tasks/\?.*"), mock_finder)
            await page.route(
                re.compile(r".*/api/tasks/entities/Q1401"),
                mock_entity,
            )
            await page.goto(base_url, wait_until="domcontentloaded")
            await page.wait_for_function(
                "document.querySelector('#country').options.length > 0"
            )
            await page.evaluate("""() => {
                const analytics = window.ScoutEditAnalytics;
                analytics.setEditEventRecorder(
                    analytics.createFakeEditEventRecorder()
                );
            }""")
            await page.select_option("#type", "any")
            await page.click("#findBtn")
            await page.wait_for_selector("#taskList > li")

            card_loading = page.locator("#taskList > li").nth(0)
            trigger_loading = card_loading.locator("[data-task-edit]")
            editor_loading = card_loading.locator("[data-task-editor]")
            await trigger_loading.click()
            await editor_loading.wait_for(state="visible")
            await asyncio.wait_for(entity_started.wait(), timeout=5)
            loading = editor_loading.locator("[data-task-editor-loading]")
            await loading.wait_for(state="visible")
            assert await loading.get_attribute("role") == "status"
            assert await loading.get_attribute("aria-live") == "polite"
            assert await loading.get_attribute("aria-atomic") == "true"
            assert await editor_loading.get_attribute("aria-busy") == "true"
            assert await editor_loading.evaluate(
                "el => document.activeElement === el"
            )
            assert await editor_loading.locator(
                "[data-task-editor-form]"
            ).is_hidden()

            release_entity.set()
            form = editor_loading.locator("[data-task-editor-form]")
            await form.wait_for(state="visible")
            statement_select = editor_loading.locator(
                "[data-task-editor-statement]"
            )
            await statement_select.wait_for(state="visible")
            assert await editor_loading.evaluate(
                "el => document.activeElement === "
                "el.querySelector('[data-task-editor-statement]')"
            )
            assert await statement_select.get_attribute("aria-required") == (
                "true"
            )
            select_labels = await statement_select.evaluate(
                "el => Array.from(el.labels || []).map("
                "label => label.textContent.trim())"
            )
            assert any(
                "Statement to reference" in label for label in select_labels
            )
            described_by = await statement_select.get_attribute(
                "aria-describedby"
            )
            assert described_by
            assert "-help" in described_by
            assert "-error" in described_by

            await page.keyboard.press("Escape")
            await editor_loading.wait_for(state="hidden")
            await page.wait_for_function(
                "!new URLSearchParams(window.location.search).has('editor')"
            )
            assert await page.evaluate("""() => {
                const trigger = document.querySelectorAll(
                    '#taskList > li [data-task-edit]'
                )[0];
                return document.activeElement === trigger;
            }""")

            card_unsupported = page.locator("#taskList > li").nth(1)
            trigger_unsupported = card_unsupported.locator("[data-task-edit]")
            editor_unsupported = card_unsupported.locator(
                "[data-task-editor]"
            )
            await trigger_unsupported.click()
            await editor_unsupported.wait_for(state="visible")
            assert await editor_unsupported.get_attribute("role") == "region"
            assert await page.get_by_role(
                "region",
                name=(
                    "Edit task: missing_award for "
                    "Unsupported Accessibility Task"
                ),
            ).count() == 1
            assert await editor_unsupported.evaluate(
                "el => document.activeElement === el"
            )
            unsupported = editor_unsupported.locator(
                "[data-task-editor-unsupported]"
            )
            assert await unsupported.get_attribute("role") == "status"
            await editor_unsupported.locator(
                "[data-task-editor-cancel]"
            ).click()
            await editor_unsupported.wait_for(state="hidden")
            await page.wait_for_function(
                "!new URLSearchParams(window.location.search).has('editor')"
            )
            assert await page.evaluate("""() => {
                const trigger = document.querySelectorAll(
                    '#taskList > li [data-task-edit]'
                )[1];
                return document.activeElement === trigger;
            }""")
            assert page_errors == []
        finally:
            release_entity.set()
            await browser.close()


def test_browser_smoke_inline_editor_loading_accessibility(live_server):
    _run_browser_scenario(_editor_loading_accessibility_flow, live_server)


async def _active_editor_control(page):
    return await page.evaluate("""() => {
        const active = document.activeElement;
        if (!active) return null;
        return {
            name: active.name || "",
            submit: active.hasAttribute("data-task-editor-submit"),
            cancel: active.hasAttribute("data-task-editor-cancel"),
            reload: active.hasAttribute("data-task-editor-reload"),
            value: "value" in active ? active.value : "",
            tag: active.tagName.toLowerCase()
        };
    }""")


async def _keyboard_all_task_forms_flow(base_url):
    task_specs = [
        ("missing_birthdate", "Q1501", "Date of Birth (P569)", "Missing date of birth"),
        ("missing_genre", "Q1502", "Genre (P136)", "Missing music genre"),
        ("missing_description", "Q1503", "Description", "Missing description"),
        ("missing_reference", "Q1504", "Reference", "This item likely lacks references"),
        ("missing_official_website", "Q1505", "Official website (P856)", "Missing official website"),
        ("missing_place_of_birth", "Q1506", "Place of birth (P19)", "Missing place of birth"),
    ]
    tasks = [
        _task_payload(
            qid=qid,
            label=f"Keyboard {task_type.replace('_', ' ').title()}",
            task_type=task_type,
            message=message,
            action=f"Original action {task_type}",
            property_label=property_label,
            difficulty="beginner",
            hint=f"Original hint {task_type}.",
        )
        for task_type, qid, property_label, message in task_specs
    ]
    payload = _response_payload(tasks, total=len(tasks))
    edit_requests = []

    async def mock_finder(route):
        await route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(payload),
        )

    async def mock_entity(route):
        qid = route.request.url.rsplit("/", 1)[-1]
        await route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps({
                "qid": qid,
                "entity": {
                    "id": qid,
                    "claims": {
                        "P27": [{
                            "id": f"{qid}$statement-1",
                            "mainsnak": {
                                "datavalue": {"value": {"id": "Q1033"}}
                            },
                            "references": [],
                        }]
                    },
                },
            }),
        )

    async def mock_edit(route):
        edit_requests.append(route.request.post_data_json)
        await route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps({"status": "saved"}),
        )

    async with playwright_api.async_playwright() as playwright:
        browser = await _launch_browser(playwright)
        try:
            page = await browser.new_page(viewport={"width": 1280, "height": 900})
            page_errors = []
            page.on("pageerror", lambda error: page_errors.append(str(error)))
            await page.route(re.compile(r".*/api/tasks/\?.*"), mock_finder)
            await page.route(
                re.compile(r".*/api/tasks/entities/Q\d+"),
                mock_entity,
            )
            await page.route(re.compile(r".*/api/tasks/edits$"), mock_edit)
            await page.goto(base_url, wait_until="domcontentloaded")
            await page.wait_for_function(
                "document.querySelector('#country').options.length > 0"
            )
            await page.evaluate("""() => {
                const analytics = window.ScoutEditAnalytics;
                analytics.setEditEventRecorder(
                    analytics.createFakeEditEventRecorder()
                );
            }""")
            await page.select_option("#type", "any")
            await page.click("#findBtn")
            await page.wait_for_selector("#taskList > li")

            for task_type, qid, property_label, message in task_specs:
                card = page.locator(
                    f'#taskList > li[data-task-type="{task_type}"]'
                )
                trigger = card.locator("[data-task-edit]")
                editor = card.locator("[data-task-editor]")
                await trigger.focus()
                await page.keyboard.press("Enter")
                await editor.wait_for(state="visible")
                if task_type == "missing_reference":
                    await editor.locator(
                        "[data-task-editor-form]"
                    ).wait_for(state="visible")

                expected_first = (
                    "genre"
                    if task_type == "missing_genre"
                    else "statement"
                    if task_type == "missing_reference"
                    else "label"
                )
                await page.wait_for_function(
                    """([name]) => {
                        const active = document.activeElement;
                        const open = document.querySelector(
                            '#taskList [data-task-editor]:not([hidden])'
                        );
                        return Boolean(
                            active &&
                            active.name === name &&
                            open &&
                            open.contains(active)
                        );
                    }""",
                    arg=[expected_first],
                )

                if task_type == "missing_genre":
                    genre_input = editor.locator('input[name="genre"]')
                    await page.keyboard.type("afro")
                    suggestions = editor.locator(
                        "[data-task-editor-suggestions]"
                    )
                    await suggestions.wait_for(state="visible")
                    assert await genre_input.get_attribute(
                        "aria-expanded"
                    ) == "true"
                    await page.keyboard.press("ArrowDown")
                    active_descendant = await genre_input.get_attribute(
                        "aria-activedescendant"
                    )
                    assert active_descendant.endswith("-option-0")
                    await page.keyboard.press("Enter")
                    assert await genre_input.input_value() == "Afrobeats"
                    assert await suggestions.is_hidden()
                    assert await genre_input.get_attribute(
                        "aria-expanded"
                    ) == "false"
                    await page.keyboard.press("Tab")
                    assert (await _active_editor_control(page))["name"] == "label"
                    await page.keyboard.press("Control+A")
                    await page.keyboard.type(f"Keyboard updated {task_type}")
                    await page.keyboard.press("Tab")
                    assert (await _active_editor_control(page))["name"] == "action"
                    await page.keyboard.press("Tab")
                    assert (await _active_editor_control(page))["name"] == "hint"
                    await page.keyboard.press("Tab")
                    assert (await _active_editor_control(page))["submit"] is True
                elif task_type == "missing_reference":
                    select = editor.locator("[data-task-editor-statement]")
                    assert await select.input_value() == f"{qid}$statement-1"
                    await page.keyboard.press("Tab")
                    assert (await _active_editor_control(page))["name"] == "label"
                    await page.keyboard.press("Control+A")
                    await page.keyboard.type(f"Keyboard updated {task_type}")
                    await page.keyboard.press("Tab")
                    assert (await _active_editor_control(page))["name"] == "action"
                    await page.keyboard.press("Tab")
                    assert (await _active_editor_control(page))["name"] == "hint"
                    await page.keyboard.press("Tab")
                    assert (await _active_editor_control(page))["submit"] is True
                else:
                    await page.keyboard.press("Control+A")
                    await page.keyboard.type(f"Keyboard updated {task_type}")
                    await page.keyboard.press("Tab")
                    assert (await _active_editor_control(page))["name"] == "action"
                    await page.keyboard.press("Control+A")
                    await page.keyboard.type(f"Keyboard action {task_type}")
                    await page.keyboard.press("Tab")
                    assert (await _active_editor_control(page))["name"] == "hint"
                    await page.keyboard.press("Tab")
                    assert (await _active_editor_control(page))["submit"] is True

                await page.keyboard.press("Enter")
                await editor.wait_for(state="hidden")
                await page.wait_for_function(
                    "!new URLSearchParams(window.location.search).has('editor')"
                )
                assert await page.evaluate(
                    """([taskType]) => {
                        const trigger = document.querySelector(
                            '#taskList > li[data-task-type="' + taskType +
                            '"] [data-task-edit]'
                        );
                        return document.activeElement === trigger;
                    }""",
                    [task_type],
                )
                assert await card.locator(".task-title").inner_text() == (
                    f"Keyboard updated {task_type}"
                )
                status = page.locator("[data-task-editor-status]")
                assert await status.is_visible()
                assert task_type in (await status.inner_text()) or (
                    "saved for" in await status.inner_text()
                )

            assert len(edit_requests) == len(task_specs)
            assert {request["taskType"] for request in edit_requests} == {
                task_type for task_type, _, _, _ in task_specs
            }
            assert page_errors == []
        finally:
            await browser.close()


def test_browser_smoke_inline_editor_keyboard_all_task_forms(live_server):
    _run_browser_scenario(_keyboard_all_task_forms_flow, live_server)


async def _autocomplete_keyboard_flow(base_url):
    task = _task_payload(
        qid="Q1601",
        label="Autocomplete Task",
        task_type="missing_genre",
        message="Missing music genre",
        action="Add a genre",
        property_label="Genre (P136)",
        difficulty="intermediate",
        hint="Check music sources.",
    )
    payload = _response_payload([task], total=1)
    edit_requests = []

    async def mock_finder(route):
        await route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(payload),
        )

    async def mock_edit(route):
        edit_requests.append(route.request.post_data_json)
        await route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps({"status": "saved"}),
        )

    async with playwright_api.async_playwright() as playwright:
        browser = await _launch_browser(playwright)
        try:
            page = await browser.new_page(viewport={"width": 1280, "height": 900})
            page_errors = []
            page.on("pageerror", lambda error: page_errors.append(str(error)))
            await page.route(re.compile(r".*/api/tasks/\?.*"), mock_finder)
            await page.route(re.compile(r".*/api/tasks/edits$"), mock_edit)
            await page.goto(base_url, wait_until="domcontentloaded")
            await page.wait_for_function(
                "document.querySelector('#country').options.length > 0"
            )
            await page.evaluate("""() => {
                const analytics = window.ScoutEditAnalytics;
                analytics.setEditEventRecorder(
                    analytics.createFakeEditEventRecorder()
                );
            }""")
            await page.select_option("#type", "any")
            await page.click("#findBtn")
            await page.wait_for_selector("#taskList > li")
            card = page.locator("#taskList > li").first
            trigger = card.locator("[data-task-edit]")
            editor = card.locator("[data-task-editor]")
            await trigger.focus()
            await page.keyboard.press("Enter")
            await editor.wait_for(state="visible")
            profile = await editor.locator(
                'input[name="genre"]'
            ).evaluate("""input => ({
                role: input.getAttribute("role"),
                autocomplete: input.getAttribute("aria-autocomplete"),
                expanded: input.getAttribute("aria-expanded"),
                controls: input.getAttribute("aria-controls")
            })""")
            assert profile == {
                "role": "combobox",
                "autocomplete": "list",
                "expanded": "false",
                "controls": await editor.locator(
                    "[data-task-editor-suggestions]"
                ).get_attribute("id"),
            }
            await page.keyboard.press("ArrowDown")
            suggestions = editor.locator("[data-task-editor-suggestions]")
            await suggestions.wait_for(state="visible")
            genre_input = editor.locator('input[name="genre"]')
            assert await genre_input.get_attribute(
                "aria-expanded"
            ) == "true"
            first_active = await genre_input.get_attribute(
                "aria-activedescendant"
            )
            await page.keyboard.press("ArrowDown")
            second_active = await genre_input.get_attribute(
                "aria-activedescendant"
            )
            assert first_active != second_active
            await page.keyboard.press("ArrowUp")
            assert await genre_input.get_attribute(
                "aria-activedescendant"
            ) == first_active
            await page.keyboard.press("Escape")
            await suggestions.wait_for(state="hidden")
            assert await editor.is_visible()
            assert await genre_input.get_attribute(
                "aria-expanded"
            ) == "false"
            assert (await _active_editor_control(page))["name"] == "genre"

            await page.keyboard.type("high")
            await suggestions.wait_for(state="visible")
            visible_options = await suggestions.locator(
                '[role="option"]:not([hidden])'
            ).all_inner_texts()
            assert visible_options == ["Highlife"]
            await page.keyboard.press("Tab")
            await suggestions.wait_for(state="hidden")
            assert (await _active_editor_control(page))["name"] == "label"
            await page.keyboard.press("Shift+Tab")
            assert (await _active_editor_control(page))["name"] == "genre"
            await page.keyboard.press("ArrowDown")
            await suggestions.wait_for(state="visible")
            await page.keyboard.press("Enter")
            assert await genre_input.input_value() == "Highlife"
            assert await suggestions.is_hidden()
            assert await genre_input.get_attribute(
                "aria-expanded"
            ) == "false"
            assert (await _active_editor_control(page))["name"] == "genre"
            await page.keyboard.press("Tab")
            assert (await _active_editor_control(page))["name"] == "label"
            await page.keyboard.press("Tab")
            assert (await _active_editor_control(page))["name"] == "action"
            await page.keyboard.press("Tab")
            assert (await _active_editor_control(page))["name"] == "hint"
            await page.keyboard.press("Tab")
            assert (await _active_editor_control(page))["submit"] is True
            await page.keyboard.press("Enter")
            await editor.wait_for(state="hidden")
            await page.wait_for_function(
                "!new URLSearchParams(window.location.search).has('editor')"
            )
            assert len(edit_requests) == 1
            assert edit_requests[0]["changes"]["genre"] == "Highlife"
            assert await page.evaluate(
                "() => document.activeElement === "
                "document.querySelector('#taskList > li [data-task-edit]')"
            )
            assert page_errors == []
        finally:
            await browser.close()


def test_browser_smoke_inline_editor_autocomplete_keyboard(live_server):
    _run_browser_scenario(_autocomplete_keyboard_flow, live_server)


async def _keyboard_error_recovery_flow(base_url):
    tasks = [
        _task_payload(
            qid="Q1701",
            label="Keyboard Validation Task",
            task_type="missing_birthdate",
            action="Original validation action",
            hint="Original validation hint.",
            difficulty="beginner",
        ),
        _task_payload(
            qid="Q1702",
            label="Keyboard Conflict Task",
            task_type="missing_genre",
            message="Missing music genre",
            action="Original conflict action",
            property_label="Genre (P136)",
            difficulty="intermediate",
            hint="Original conflict hint.",
        ),
    ]
    payload = _response_payload(tasks, total=2)
    mode = {"value": "success"}
    edit_requests = []

    async def mock_finder(route):
        await route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(payload),
        )

    async def mock_edit(route):
        body = route.request.post_data_json
        edit_requests.append(body)
        if body["taskType"] == "missing_genre" and mode["value"] == "conflict":
            await route.fulfill(
                status=409,
                content_type="application/json",
                body=json.dumps({
                    "error": (
                        "This task changed since you opened it. Review the "
                        "latest values and try again."
                    ),
                    "code": "conflict",
                }),
            )
        else:
            await route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps({"status": "saved"}),
            )

    async with playwright_api.async_playwright() as playwright:
        browser = await _launch_browser(playwright)
        try:
            page = await browser.new_page(viewport={"width": 1280, "height": 900})
            page_errors = []
            page.on("pageerror", lambda error: page_errors.append(str(error)))
            await page.route(re.compile(r".*/api/tasks/\?.*"), mock_finder)
            await page.route(re.compile(r".*/api/tasks/edits$"), mock_edit)
            await page.goto(base_url, wait_until="domcontentloaded")
            await page.wait_for_function(
                "document.querySelector('#country').options.length > 0"
            )
            await page.evaluate("""() => {
                const analytics = window.ScoutEditAnalytics;
                analytics.setEditEventRecorder(
                    analytics.createFakeEditEventRecorder()
                );
            }""")
            await page.select_option("#type", "any")
            await page.click("#findBtn")
            await page.wait_for_selector("#taskList > li")

            # Client validation error: focus moves to the alert, then Tab
            # reaches the first invalid field so the user can recover.
            card_validation = page.locator(
                '#taskList > li[data-task-type="missing_birthdate"]'
            )
            trigger_validation = card_validation.locator("[data-task-edit]")
            editor_validation = card_validation.locator("[data-task-editor]")
            await trigger_validation.focus()
            await page.keyboard.press("Enter")
            await editor_validation.wait_for(state="visible")
            label_input = editor_validation.locator('input[name="label"]')
            action_input = editor_validation.locator(
                'textarea[name="action"]'
            )
            await page.keyboard.press("Control+A")
            await page.keyboard.press("Backspace")
            await page.keyboard.press("Tab")
            assert (await _active_editor_control(page))["name"] == "action"
            await page.keyboard.press("Control+A")
            await page.keyboard.press("Backspace")
            await page.keyboard.press("Tab")
            assert (await _active_editor_control(page))["name"] == "hint"
            await page.keyboard.press("Tab")
            assert (await _active_editor_control(page))["submit"] is True
            await page.keyboard.press("Enter")
            validation = editor_validation.locator(
                "[data-task-editor-validation]"
            )
            await validation.wait_for(state="visible")
            assert await page.evaluate(
                "() => document.activeElement === document.querySelector("
                "'#taskList [data-task-editor]:not([hidden]) "
                "[data-task-editor-validation]')"
            )
            await page.keyboard.press("Tab")
            assert (await _active_editor_control(page))["name"] == "label"
            await page.keyboard.type("Keyboard Recovered Label")
            await page.keyboard.press("Tab")
            assert (await _active_editor_control(page))["name"] == "action"
            await page.keyboard.type("Keyboard Recovered Action")
            await page.keyboard.press("Tab")
            assert (await _active_editor_control(page))["name"] == "hint"
            await page.keyboard.press("Tab")
            assert (await _active_editor_control(page))["submit"] is True
            await page.keyboard.press("Enter")
            await editor_validation.wait_for(state="hidden")
            await page.wait_for_function(
                "!new URLSearchParams(window.location.search).has('editor')"
            )
            assert await page.evaluate(
                """() => document.activeElement === document.querySelector(
                    '#taskList > li[data-task-type="missing_birthdate"] ' +
                    '[data-task-edit]'
                )"""
            )
            assert await card_validation.locator(".task-title").inner_text() == (
                "Keyboard Recovered Label"
            )

            # Cancel is keyboard reachable; a dirty cancel opens the discard
            # dialog, which is also operable entirely from the keyboard.
            await trigger_validation.focus()
            await page.keyboard.press("Enter")
            await editor_validation.wait_for(state="visible")
            await page.keyboard.type("Unsaved keyboard change")
            await page.keyboard.press("Tab")
            assert (await _active_editor_control(page))["name"] == "action"
            await page.keyboard.press("Tab")
            assert (await _active_editor_control(page))["name"] == "hint"
            await page.keyboard.press("Tab")
            assert (await _active_editor_control(page))["submit"] is True
            await page.keyboard.press("Tab")
            assert (await _active_editor_control(page))["cancel"] is True
            await page.keyboard.press("Enter")
            overlay = page.locator("[data-task-discard-overlay]")
            await overlay.wait_for(state="visible")
            assert await page.evaluate(
                "() => document.activeElement === document.querySelector("
                "'[data-task-discard-continue]')"
            )
            await page.keyboard.press("Tab")
            assert await page.evaluate(
                "() => document.activeElement === document.querySelector("
                "'[data-task-discard-confirm]')"
            )
            await page.keyboard.press("Enter")
            await overlay.wait_for(state="hidden")
            await editor_validation.wait_for(state="hidden")
            await page.wait_for_function(
                "!new URLSearchParams(window.location.search).has('editor')"
            )
            assert await page.evaluate(
                """() => document.activeElement === document.querySelector(
                    '#taskList > li[data-task-type="missing_birthdate"] ' +
                    '[data-task-edit]'
                )"""
            )
            assert await card_validation.locator(".task-title").inner_text() == (
                "Keyboard Recovered Label"
            )

            # Conflict: general alert receives focus, Tab reaches Reload, Enter
            # resets the form to the task values and returns focus to the first
            # field so the contributor can retry entirely by keyboard.
            card_conflict = page.locator(
                '#taskList > li[data-task-type="missing_genre"]'
            )
            trigger_conflict = card_conflict.locator("[data-task-edit]")
            editor_conflict = card_conflict.locator("[data-task-editor]")
            mode["value"] = "conflict"
            await trigger_conflict.focus()
            await page.keyboard.press("Enter")
            await editor_conflict.wait_for(state="visible")
            await page.keyboard.press("ArrowDown")
            await page.keyboard.press("Enter")
            assert await editor_conflict.locator(
                'input[name="genre"]'
            ).input_value() == "Afrobeats"
            await page.keyboard.press("Tab")
            await page.keyboard.press("Control+A")
            await page.keyboard.type("Changed During Conflict")
            await page.keyboard.press("Tab")
            await page.keyboard.press("Tab")
            await page.keyboard.press("Tab")
            assert (await _active_editor_control(page))["submit"] is True
            await page.keyboard.press("Enter")
            form_error = editor_conflict.locator(
                "[data-task-editor-form-error]"
            )
            await form_error.wait_for(state="visible")
            assert await page.evaluate(
                "() => document.activeElement === document.querySelector("
                "'#taskList [data-task-editor]:not([hidden]) "
                "[data-task-editor-form-error]')"
            )
            await page.keyboard.press("Tab")
            active = await _active_editor_control(page)
            assert active["reload"] is True
            reload_button = editor_conflict.locator(
                "[data-task-editor-reload]"
            )
            assert await reload_button.inner_text() == "Reload"
            await page.keyboard.press("Enter")
            await form_error.wait_for(state="hidden")
            assert await editor_conflict.is_visible()
            assert await editor_conflict.locator(
                'input[name="genre"]'
            ).input_value() == ""
            assert await editor_conflict.locator(
                'input[name="label"]'
            ).input_value() == "Keyboard Conflict Task"
            assert await editor_conflict.get_attribute(
                "data-submitting"
            ) == "false"
            assert (await _active_editor_control(page))["name"] == "genre"
            mode["value"] = "success"
            await page.keyboard.press("ArrowDown")
            await page.keyboard.press("Enter")
            assert await editor_conflict.locator(
                'input[name="genre"]'
            ).input_value() == "Afrobeats"
            await page.keyboard.press("Tab")
            assert (await _active_editor_control(page))["name"] == "label"
            await page.keyboard.press("Tab")
            assert (await _active_editor_control(page))["name"] == "action"
            await page.keyboard.press("Tab")
            assert (await _active_editor_control(page))["name"] == "hint"
            await page.keyboard.press("Tab")
            assert (await _active_editor_control(page))["submit"] is True
            await page.keyboard.press("Enter")
            await editor_conflict.wait_for(state="hidden")
            await page.wait_for_function(
                "!new URLSearchParams(window.location.search).has('editor')"
            )
            assert await page.evaluate(
                """() => document.activeElement === document.querySelector(
                    '#taskList > li[data-task-type="missing_genre"] ' +
                    '[data-task-edit]'
                )"""
            )
            assert [request["taskType"] for request in edit_requests].count(
                "missing_genre"
            ) == 2
            assert [request["taskType"] for request in edit_requests].count(
                "missing_birthdate"
            ) == 1
            assert page_errors == []
        finally:
            await browser.close()


def test_browser_smoke_inline_editor_keyboard_error_recovery(live_server):
    _run_browser_scenario(_keyboard_error_recovery_flow, live_server)


async def _inline_edit_localization_flow(base_url):
    task = _task_payload(
        qid="Q1801",
        label="Localization Task",
        task_type="missing_birthdate",
        action="Original action",
        hint="Original hint.",
        difficulty="beginner",
    )
    payload = _response_payload([task], total=1)
    mode = {"value": "validation"}
    edit_requests = []

    async def mock_finder(route):
        await route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(payload),
        )

    async def mock_edit(route):
        edit_requests.append(route.request.post_data_json)
        current = mode["value"]
        if current == "validation":
            await route.fulfill(
                status=400,
                content_type="application/json",
                body=json.dumps({
                    "error": "RAW_SERVER_VALIDATION_TEXT",
                    "code": "validation_error",
                    "fieldErrors": {
                        "label": "RAW_SERVER_LABEL_FIELD_TEXT",
                        "action": "RAW_SERVER_ACTION_FIELD_TEXT",
                    },
                    "fieldErrorCodes": {
                        "label": "label_required",
                        "action": "action_required",
                    },
                }),
            )
        elif current == "legacy_fallback":
            await route.fulfill(
                status=400,
                content_type="application/json",
                body=json.dumps({
                    "error": "RAW_LEGACY_SERVER_TEXT",
                    "code": "validation_error",
                    "fieldErrors": {
                        "label": "RAW_LEGACY_FIELD_TEXT",
                    },
                }),
            )
        elif current == "conflict":
            await route.fulfill(
                status=409,
                content_type="application/json",
                body=json.dumps({
                    "error": "RAW_SERVER_CONFLICT_TEXT",
                    "code": "conflict",
                    "outcome": "not_applied",
                    "retryable": False,
                }),
            )
        elif current == "upstream":
            await route.fulfill(
                status=502,
                content_type="application/json",
                body=json.dumps({
                    "error": "RAW_SERVER_UPSTREAM_TEXT",
                    "code": "upstream_failure",
                    "outcome": "not_applied",
                    "retryable": True,
                }),
            )
        elif current == "unknown":
            await route.fulfill(
                status=500,
                content_type="application/json",
                body=json.dumps({
                    "error": "RAW_SERVER_UNKNOWN_TEXT",
                    "code": "future_error_code",
                    "outcome": "not_applied",
                    "retryable": True,
                }),
            )
        else:
            await route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps({"status": "saved"}),
            )

    async with playwright_api.async_playwright() as playwright:
        browser = await _launch_browser(playwright)
        try:
            page = await browser.new_page(viewport={"width": 1280, "height": 900})
            page_errors = []
            page.on("pageerror", lambda error: page_errors.append(str(error)))
            await page.route(re.compile(r".*/api/tasks/\?.*"), mock_finder)
            await page.route(re.compile(r".*/api/tasks/edits$"), mock_edit)
            await page.goto(base_url, wait_until="domcontentloaded")
            await page.wait_for_function(
                "document.querySelector('#country').options.length > 0"
            )
            await page.evaluate("""() => {
                const analytics = window.ScoutEditAnalytics;
                analytics.setEditEventRecorder(
                    analytics.createFakeEditEventRecorder()
                );
            }""")
            i18n_contract = await page.evaluate("""() => {
                const i18n = window.ScoutI18n;
                const result = {};
                result.enConflict = i18n.t("errors.conflict");
                result.missingDefault = i18n.t("missing.translation.key");
                result.missingCustom = i18n.t(
                    "missing.translation.key",
                    {},
                    "Safe custom fallback"
                );
                i18n.setLocale("fr");
                result.missingLocale = i18n.t("errors.conflict");
                i18n.registerCatalog("fr", {
                    "errors.conflict": (
                        "Cette tâche a changé. Rechargez et réessayez."
                    )
                });
                result.french = i18n.t("errors.conflict");
                result.partialFallback = i18n.t("errors.upstream_failure");
                i18n.resetLocale();
                result.afterReset = i18n.t("errors.conflict");
                result.interpolated = i18n.t(
                    "success.missing_birthdate",
                    { qid: "Q42" }
                );
                return result;
            }""")
            assert i18n_contract["enConflict"] == (
                "This task changed since you opened it. Review the latest "
                "values and try again."
            )
            assert i18n_contract["missingDefault"] == (
                "Something went wrong while saving. Please try again."
            )
            assert i18n_contract["missingCustom"] == "Safe custom fallback"
            assert i18n_contract["missingLocale"] == (
                i18n_contract["enConflict"]
            )
            assert i18n_contract["french"] == (
                "Cette tâche a changé. Rechargez et réessayez."
            )
            assert i18n_contract["partialFallback"] == (
                "No changes were saved because an upstream service is "
                "unavailable. You can safely try again."
            )
            assert i18n_contract["afterReset"] == i18n_contract["enConflict"]
            assert i18n_contract["interpolated"] == (
                "Date of birth task guidance saved for Q42."
            )

            await page.select_option("#type", "any")
            await page.click("#findBtn")
            await page.wait_for_selector("#taskList > li")
            card = page.locator("#taskList > li").first
            editor = card.locator("[data-task-editor]")
            await card.locator("[data-task-edit]").click()
            await editor.wait_for(state="visible")
            submit_button = editor.locator("[data-task-editor-submit]")
            validation = editor.locator("[data-task-editor-validation]")
            form_error = editor.locator("[data-task-editor-form-error]")
            label_field = editor.locator('[data-task-editor-field="label"]')
            action_field = editor.locator('[data-task-editor-field="action"]')

            # Structured validation codes map to translations; raw server
            # error/field strings are never shown.
            mode["value"] = "validation"
            await submit_button.click()
            await validation.wait_for(state="visible")
            validation_text = await validation.inner_text()
            assert "Please fix the following before saving:" in validation_text
            assert "Task label is required." in validation_text
            assert "What to do is required." in validation_text
            assert await label_field.locator(
                "[data-field-error]"
            ).inner_text() == "Task label is required."
            assert await action_field.locator(
                "[data-field-error]"
            ).inner_text() == "What to do is required."
            editor_text = await editor.inner_text()
            for raw_text in (
                "RAW_SERVER_VALIDATION_TEXT",
                "RAW_SERVER_LABEL_FIELD_TEXT",
                "RAW_SERVER_ACTION_FIELD_TEXT",
            ):
                assert raw_text not in editor_text
                assert raw_text not in validation_text

            # Unstructured legacy field errors use a safe localized fallback.
            mode["value"] = "legacy_fallback"
            await submit_button.click()
            await validation.wait_for(state="visible")
            fallback_text = await validation.inner_text()
            assert "Task label is not valid." in fallback_text
            assert await label_field.locator(
                "[data-field-error]"
            ).inner_text() == "Task label is not valid."
            assert "RAW_LEGACY_SERVER_TEXT" not in await editor.inner_text()
            assert "RAW_LEGACY_FIELD_TEXT" not in await editor.inner_text()

            # Conflict and upstream failures use translation keys, not the
            # raw server error body.
            mode["value"] = "conflict"
            await submit_button.click()
            await form_error.wait_for(state="visible")
            conflict_text = await form_error.inner_text()
            assert "changed since you opened it" in conflict_text
            assert "RAW_SERVER_CONFLICT_TEXT" not in conflict_text
            assert await form_error.locator(
                "[data-task-editor-reload]"
            ).inner_text() == "Reload"

            # A translated conflict message is used when available; an
            # untranslated error falls back to English instead of raw text.
            await page.evaluate("""() => {
                window.ScoutI18n.setLocale("fr");
            }""")
            mode["value"] = "conflict"
            await submit_button.click()
            await page.wait_for_function(
                "document.querySelector("
                "'[data-task-editor-form-error]').textContent"
                ".includes('Cette tâche a changé')"
            )
            french_conflict = await form_error.inner_text()
            assert "Cette tâche a changé. Rechargez et réessayez." in french_conflict
            assert "RAW_SERVER_CONFLICT_TEXT" not in french_conflict

            mode["value"] = "upstream"
            await submit_button.click()
            await page.wait_for_function(
                "document.querySelector("
                "'[data-task-editor-form-error]').textContent"
                ".includes('upstream service is unavailable')"
            )
            upstream_text = await form_error.inner_text()
            assert "RAW_SERVER_UPSTREAM_TEXT" not in upstream_text

            mode["value"] = "unknown"
            await submit_button.click()
            await page.wait_for_function(
                "document.querySelector("
                "'[data-task-editor-form-error]').textContent"
                ".includes('could not confirm whether your change was saved')"
            )
            unknown_text = await form_error.inner_text()
            assert "RAW_SERVER_UNKNOWN_TEXT" not in unknown_text

            # Success confirmation uses the active locale and falls back to
            # English when the locale has no success translation.
            await page.evaluate("""() => {
                window.ScoutI18n.registerCatalog("fr", {
                    "success.missing_birthdate": (
                        "Tâche enregistrée pour {qid}."
                    )
                });
                window.ScoutI18n.setLocale("fr");
            }""")
            mode["value"] = "success"
            await submit_button.click()
            await editor.wait_for(state="hidden")
            await page.wait_for_function(
                "!new URLSearchParams(window.location.search).has('editor')"
            )
            status = page.locator("[data-task-editor-status]")
            assert await status.is_visible()
            assert await status.inner_text() == "Tâche enregistrée pour Q1801."

            await card.locator("[data-task-edit]").click()
            await editor.wait_for(state="visible")
            await page.evaluate("""() => {
                window.ScoutI18n.setLocale("de");
            }""")
            mode["value"] = "success"
            await editor.locator("[data-task-editor-submit]").click()
            await editor.wait_for(state="hidden")
            await page.wait_for_function(
                "!new URLSearchParams(window.location.search).has('editor')"
            )
            assert await status.inner_text() == (
                "Date of birth task guidance saved for Q1801."
            )
            assert len(edit_requests) == 8
            assert page_errors == []
        finally:
            await browser.close()


def test_browser_smoke_inline_edit_localization(live_server):
    _run_browser_scenario(_inline_edit_localization_flow, live_server)


async def _network_retry_guidance_flow(base_url):
    task = _task_payload(
        qid="Q1901",
        label="Retry Guidance Task",
        task_type="missing_birthdate",
        action="Original action",
        hint="Original hint.",
        difficulty="beginner",
    )
    payload = _response_payload([task], total=1)
    mode = {"value": "timeout"}
    release_timeout = asyncio.Event()
    edit_requests = []

    async def mock_finder(route):
        await route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(payload),
        )

    async def mock_edit(route):
        edit_requests.append(route.request.post_data_json)
        current = mode["value"]
        if current == "timeout":
            await release_timeout.wait()
            try:
                await route.fulfill(
                    status=200,
                    content_type="application/json",
                    body=json.dumps({"status": "saved"}),
                )
            except Exception:
                pass
        elif current == "network_error":
            await route.abort("failed")
        elif current == "upstream_timeout":
            await route.fulfill(
                status=504,
                content_type="application/json",
                body=json.dumps({
                    "error": "RAW_SERVER_TIMEOUT_TEXT",
                    "code": "upstream_timeout",
                    "outcome": "unknown",
                    "retryable": False,
                }),
            )
        elif current == "upstream_unknown":
            await route.fulfill(
                status=502,
                content_type="application/json",
                body=json.dumps({
                    "error": "RAW_SERVER_UNKNOWN_OUTCOME_TEXT",
                    "code": "upstream_outcome_unknown",
                    "outcome": "unknown",
                    "retryable": False,
                }),
            )
        elif current == "upstream_confirmed":
            await route.fulfill(
                status=502,
                content_type="application/json",
                body=json.dumps({
                    "error": "RAW_SERVER_CONFIRMED_FAILURE_TEXT",
                    "code": "upstream_failure",
                    "outcome": "not_applied",
                    "retryable": True,
                }),
            )
        else:
            await route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps({"status": "saved"}),
            )

    async with playwright_api.async_playwright() as playwright:
        browser = await _launch_browser(playwright)
        try:
            page = await browser.new_page(viewport={"width": 1280, "height": 900})
            page_errors = []
            page.on("pageerror", lambda error: page_errors.append(str(error)))
            await page.route(re.compile(r".*/api/tasks/\?.*"), mock_finder)
            await page.route(re.compile(r".*/api/tasks/edits$"), mock_edit)
            await page.goto(base_url, wait_until="domcontentloaded")
            await page.wait_for_function(
                "document.querySelector('#country').options.length > 0"
            )
            await page.evaluate("""() => {
                const analytics = window.ScoutEditAnalytics;
                analytics.setEditEventRecorder(
                    analytics.createFakeEditEventRecorder()
                );
                window.SCOUT_EDIT_REQUEST_TIMEOUT_MS = 150;
            }""")
            await page.select_option("#type", "any")
            await page.click("#findBtn")
            await page.wait_for_selector("#taskList > li")
            card = page.locator("#taskList > li").first
            trigger = card.locator("[data-task-edit]")
            editor = card.locator("[data-task-editor]")
            submit_button = editor.locator("[data-task-editor-submit]")
            form_error = editor.locator("[data-task-editor-form-error]")
            guidance = editor.locator("[data-task-editor-guidance]")
            verify_link = editor.locator("[data-task-editor-verify-link]")

            async def open_editor():
                await trigger.click()
                await editor.wait_for(state="visible")

            async def close_editor():
                await editor.locator("[data-task-editor-cancel]").click()
                await editor.wait_for(state="hidden")
                await page.wait_for_function(
                    "!new URLSearchParams(window.location.search).has('editor')"
                )

            # Client-side timeout: unknown outcome, guidance shown, no retry
            # and no automatic duplicate request.
            await open_editor()
            await submit_button.click()
            await form_error.wait_for(state="visible")
            timeout_text = await form_error.inner_text()
            assert "timed out before Scout could confirm whether your change was saved" in timeout_text
            assert "RAW_SERVER_TIMEOUT_TEXT" not in timeout_text
            assert "Check the item on Wikidata" in await guidance.inner_text()
            assert "close and reopen the editor" in await guidance.inner_text()
            assert await verify_link.is_visible()
            assert await verify_link.get_attribute("href") == (
                "https://www.wikidata.org/wiki/Q1901"
            )
            assert await verify_link.get_attribute("target") == "_blank"
            assert await verify_link.get_attribute("rel") == "noopener"
            assert await submit_button.is_disabled()
            assert await editor.get_attribute(
                "data-outcome-uncertain"
            ) == "true"
            assert len(edit_requests) == 1
            await page.wait_for_timeout(350)
            assert len(edit_requests) == 1
            await editor.locator("[data-task-editor-form]").evaluate(
                "form => form.dispatchEvent(new Event("
                "'submit', {bubbles: true, cancelable: true}))"
            )
            await page.wait_for_timeout(100)
            assert len(edit_requests) == 1
            release_timeout.set()
            await close_editor()
            # Later scenarios return real responses; avoid racing the client
            # timeout under full-suite load.
            await page.evaluate(
                "() => { window.SCOUT_EDIT_REQUEST_TIMEOUT_MS = 5000; }"
            )

            # Immediate network failure: also treated as unknown.
            mode["value"] = "network_error"
            await open_editor()
            assert not await submit_button.is_disabled()
            await submit_button.click()
            await form_error.wait_for(state="visible")
            network_text = await form_error.inner_text()
            assert "lost connection before it could confirm whether your change was saved" in network_text
            assert await guidance.is_visible()
            assert await verify_link.is_visible()
            assert await submit_button.is_disabled()
            assert len(edit_requests) == 2
            await page.wait_for_timeout(200)
            assert len(edit_requests) == 2
            await close_editor()

            # Server-reported timeout/uncertain upstream outcomes.
            mode["value"] = "upstream_timeout"
            await open_editor()
            await submit_button.click()
            await form_error.wait_for(state="visible")
            server_timeout_text = await form_error.inner_text()
            assert "timed out before Scout could confirm whether your change was saved" in server_timeout_text
            assert "RAW_SERVER_TIMEOUT_TEXT" not in server_timeout_text
            assert await guidance.is_visible()
            assert await verify_link.is_visible()
            assert await submit_button.is_disabled()
            assert len(edit_requests) == 3
            await close_editor()

            mode["value"] = "upstream_unknown"
            await open_editor()
            await submit_button.click()
            await form_error.wait_for(state="visible")
            unknown_text = await form_error.inner_text()
            assert "could not confirm whether your change was saved" in unknown_text
            assert "RAW_SERVER_UNKNOWN_OUTCOME_TEXT" not in unknown_text
            assert await guidance.is_visible()
            assert await verify_link.is_visible()
            assert await submit_button.is_disabled()
            assert len(edit_requests) == 4
            await close_editor()

            # Confirmed pre-write failure: no changes were saved, so retry is
            # safe and available without automatic retry.
            mode["value"] = "upstream_confirmed"
            await open_editor()
            await submit_button.click()
            await form_error.wait_for(state="visible")
            confirmed_text = await form_error.inner_text()
            assert "No changes were saved" in confirmed_text
            assert "safely try again" in confirmed_text
            assert "RAW_SERVER_CONFIRMED_FAILURE_TEXT" not in confirmed_text
            assert await guidance.count() == 0
            assert await verify_link.count() == 0
            assert not await submit_button.is_disabled()
            assert await editor.get_attribute(
                "data-outcome-uncertain"
            ) == "false"
            assert len(edit_requests) == 5
            await page.wait_for_timeout(200)
            assert len(edit_requests) == 5

            mode["value"] = "success"
            await submit_button.click()
            await editor.wait_for(state="hidden")
            await page.wait_for_function(
                "!new URLSearchParams(window.location.search).has('editor')"
            )
            assert len(edit_requests) == 6
            status = page.locator("[data-task-editor-status]")
            assert await status.is_visible()
            assert await card.locator(".task-title").inner_text() == (
                "Retry Guidance Task"
            )
            assert page_errors == []
        finally:
            release_timeout.set()
            await browser.close()


def test_browser_smoke_inline_edit_network_retry_guidance(live_server):
    _run_browser_scenario(_network_retry_guidance_flow, live_server)


async def _results_refresh_helper_unit_flow(base_url):
    async with playwright_api.async_playwright() as playwright:
        browser = await _launch_browser(playwright)
        try:
            page = await browser.new_page(viewport={"width": 1280, "height": 900})
            page_errors = []
            page.on("pageerror", lambda error: page_errors.append(str(error)))
            await page.goto(base_url, wait_until="domcontentloaded")
            contract = await page.evaluate("""async () => {
                const api = window.ScoutResultsRefresh;
                const sourceHistory = [null, 42];
                const sourcePaging = {
                    cursor: 42,
                    nextCursor: 84,
                    limit: 20,
                    total: 120,
                    capped: true,
                    sampled: true,
                    discovering: false
                };
                const state = api.captureState({
                    filters: {
                        country: "Q1033",
                        topic: "writers",
                        type: "missing_description",
                        difficulty: "intermediate",
                        sort: "title"
                    },
                    cursorHistory: sourceHistory,
                    currentPage: 1,
                    paging: sourcePaging,
                    context: "Nigeria · Writers · Description · Intermediate · Title",
                    limit: 20
                });
                sourceHistory.push(99);
                sourcePaging.total = 0;
                const firstUrl = api.buildRefreshUrl(state);
                const secondUrl = api.buildRefreshUrl(api.captureState({
                    filters: {
                        country: "all",
                        topic: "all",
                        type: "any",
                        difficulty: "",
                        sort: ""
                    },
                    cursorHistory: [null],
                    currentPage: 0,
                    paging: {},
                    context: "All · All · Any",
                    live: true,
                    limit: 20
                }));
                const requests = [];
                const fetchImpl = async (url, init) => {
                    requests.push({ url, init });
                    return {
                        ok: true,
                        status: 200,
                        json: async () => ({
                            tasks: [
                                {
                                    qid: "Q42",
                                    taskType: "missing_description",
                                    label: "Server Label",
                                    action: "Server Action",
                                    hint: "Server Hint"
                                },
                                {
                                    qid: "Q43",
                                    taskType: "missing_birthdate",
                                    label: "Other"
                                }
                            ],
                            total: 45,
                            nextCursor: 84,
                            capped: false,
                            sampled: true,
                            discovering: false
                        })
                    };
                };
                const fetched = await api.fetchFilteredResults({
                    state,
                    fetchImpl,
                    updatedTasks: [{
                        qid: "Q42",
                        taskType: "missing_description",
                        label: "Local Updated Label"
                    }]
                });
                const errorResult = await api.fetchFilteredResults({
                    state,
                    fetchImpl: async () => ({
                        ok: false,
                        status: 503,
                        json: async () => ({ error: "down" })
                    })
                });
                const merged = api.applyUpdatedTasks(
                    [{ qid: "Q1", taskType: "t", label: "Old" }],
                    { qid: "Q1", taskType: "t", label: "New" }
                );
                return {
                    state,
                    firstUrl,
                    secondUrl,
                    requests,
                    fetched,
                    errorResult,
                    merged
                };
            }""")
            state = contract["state"]
            assert state["filters"] == {
                "country": "Q1033",
                "topic": "writers",
                "type": "missing_description",
                "difficulty": "intermediate",
                "sort": "title",
            }
            assert state["cursorHistory"] == [None, 42]
            assert state["currentCursor"] == 42
            assert state["currentPage"] == 1
            assert state["paging"]["total"] == 120
            assert state["context"] == (
                "Nigeria · Writers · Description · Intermediate · Title"
            )
            first = urllib.parse.parse_qs(
                urllib.parse.urlparse(contract["firstUrl"]).query
            )
            assert first == {
                "country": ["Q1033"],
                "topic": ["writers"],
                "type": ["missing_description"],
                "meta": ["1"],
                "limit": ["20"],
                "difficulty": ["intermediate"],
                "sort": ["title"],
                "cursor": ["42"],
            }
            second = urllib.parse.parse_qs(
                urllib.parse.urlparse(contract["secondUrl"]).query
            )
            assert second == {
                "country": ["all"],
                "topic": ["all"],
                "type": ["any"],
                "meta": ["1"],
                "limit": ["20"],
                "live": ["1"],
            }
            fetched = contract["fetched"]
            assert fetched["ok"] is True
            assert fetched["context"] == state["context"]
            assert fetched["cursorHistory"] == [None, 42]
            assert fetched["currentPage"] == 1
            assert fetched["filters"] == state["filters"]
            assert fetched["paging"] == {
                "total": 45,
                "cursor": 42,
                "nextCursor": 84,
                "capped": False,
                "sampled": True,
                "discovering": False,
            }
            assert fetched["tasks"][0]["label"] == "Local Updated Label"
            assert fetched["tasks"][0]["action"] == "Server Action"
            assert fetched["tasks"][1]["label"] == "Other"
            assert contract["errorResult"]["ok"] is False
            assert contract["errorResult"]["status"] == 503
            assert contract["merged"] == [{
                "qid": "Q1",
                "taskType": "t",
                "label": "New",
            }]
            assert len(contract["requests"]) == 1
            assert page_errors == []
        finally:
            await browser.close()


def test_browser_smoke_results_refresh_helper_contracts(live_server):
    _run_browser_scenario(_results_refresh_helper_unit_flow, live_server)


async def _filtered_results_refresh_flow(base_url):
    finder_requests = []
    phase = {"value": "page_one"}

    def make_writer_task(index):
        task = _task_payload(
            qid=f"Q{4000 + index}",
            label=f"Refresh Writer {index}",
            task_type="missing_description",
            message="Missing description",
            action=f"Write refresh description {index}",
            property_label="Description",
            difficulty="beginner",
            hint=f"Use refresh source {index}.",
        )
        task["country"] = "Nigeria"
        task["topic"] = "writers"
        task["language"] = "en"
        return task

    async def mock_finder(route):
        parsed = urllib.parse.urlparse(route.request.url)
        params = urllib.parse.parse_qs(parsed.query)
        finder_requests.append(params)
        cursor = params.get("cursor", [None])[0]
        if cursor == "20":
            tasks = [make_writer_task(20), make_writer_task(21)]
            payload = _response_payload(tasks, total=22)
            payload["nextCursor"] = None
            payload["cursor"] = 20
        else:
            tasks = [make_writer_task(i) for i in range(1, 21)]
            payload = _response_payload(tasks, total=40)
            payload["nextCursor"] = 20
            payload["cursor"] = None
        await route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(payload),
        )

    async with playwright_api.async_playwright() as playwright:
        browser = await _launch_browser(playwright)
        try:
            page = await browser.new_page(viewport={"width": 1280, "height": 900})
            page_errors = []
            page.on("pageerror", lambda error: page_errors.append(str(error)))
            await page.route(re.compile(r".*/api/tasks/\?.*"), mock_finder)
            await page.goto(base_url, wait_until="domcontentloaded")
            await page.wait_for_function(
                "document.querySelector('#country').options.length > 0"
            )
            assert await page.evaluate(
                "() => Boolean(window.ScoutResultsRefresh && "
                "window.ScoutTaskFinder && window.refreshFilteredResults)"
            )
            await page.select_option("#topic", "writers")
            await page.select_option("#type", "missing_description")
            await page.select_option("#difficulty", "beginner")
            await page.select_option("#sort", "title")
            await page.click("#findBtn")
            await page.wait_for_selector("#taskList > li")
            await page.click("#nextPageBtn")
            await page.wait_for_function(
                "document.getElementById('pageStatus').textContent === 'Batch 2'"
            )
            await page.wait_for_function(
                "document.querySelectorAll('#taskList > li').length === 2"
            )
            filters_before = {
                selector: await page.input_value(selector)
                for selector in (
                    "#country", "#topic", "#type", "#difficulty", "#sort"
                )
            }
            context_before = await page.inner_text("#resultsContext")
            count_before = await page.inner_text("#taskCount")
            assert filters_before == {
                "#country": "Q1033",
                "#topic": "writers",
                "#type": "missing_description",
                "#difficulty": "beginner",
                "#sort": "title",
            }
            assert "Batch 2" == await page.inner_text("#pageStatus")
            assert not await page.is_disabled("#previousPageBtn")

            # Refresh uses the active filters, sort, cursor, context, and page.
            requests_before = len(finder_requests)
            refreshed = await page.evaluate(
                "() => window.refreshFilteredResults()"
            )
            assert refreshed["ok"] is True
            assert refreshed["context"] == context_before
            assert len(finder_requests) == requests_before + 1
            refresh_params = finder_requests[-1]
            assert refresh_params["country"] == ["Q1033"]
            assert refresh_params["topic"] == ["writers"]
            assert refresh_params["type"] == ["missing_description"]
            assert refresh_params["difficulty"] == ["beginner"]
            assert refresh_params["sort"] == ["title"]
            assert refresh_params["cursor"] == ["20"]
            assert refresh_params["meta"] == ["1"]
            assert refresh_params["limit"] == ["20"]
            assert await page.inner_text("#resultsContext") == context_before
            assert await page.input_value("#topic") == "writers"
            assert await page.input_value("#type") == "missing_description"
            assert await page.input_value("#difficulty") == "beginner"
            assert await page.input_value("#sort") == "title"
            assert await page.inner_text("#taskCount") == count_before
            assert await page.inner_text("#pageStatus") == "Batch 2"
            assert not await page.is_disabled("#previousPageBtn")
            assert await page.is_disabled("#nextPageBtn")

            # Cursor history remains usable after refresh.
            await page.click("#previousPageBtn")
            await page.wait_for_function(
                "document.getElementById('pageStatus').textContent === 'Batch 1'"
            )
            assert finder_requests[-1].get("cursor") is None

            # A second configuration with different sort/no difficulty stays
            # intact when refreshed.
            await page.select_option("#difficulty", "")
            await page.select_option("#sort", "freshness")
            await page.click("#findBtn")
            await page.wait_for_function(
                "document.querySelectorAll('#taskList > li').length === 20"
            )
            filters_second = {
                selector: await page.input_value(selector)
                for selector in (
                    "#country", "#topic", "#type", "#difficulty", "#sort"
                )
            }
            context_second = await page.inner_text("#resultsContext")
            await page.evaluate("() => window.ScoutTaskFinder.refreshFilteredResults()")
            second_refresh = finder_requests[-1]
            assert second_refresh["sort"] == ["freshness"]
            assert "difficulty" not in second_refresh
            assert second_refresh.get("cursor") is None
            assert second_refresh["type"] == ["missing_description"]
            assert {
                selector: await page.input_value(selector)
                for selector in (
                    "#country", "#topic", "#type", "#difficulty", "#sort"
                )
            } == filters_second
            assert await page.inner_text("#resultsContext") == context_second
            assert page_errors == []
        finally:
            await browser.close()


def test_browser_smoke_filtered_results_refresh_preserves_state(live_server):
    _run_browser_scenario(_filtered_results_refresh_flow, live_server)


async def _edit_refresh_and_conflict_recovery_flow(base_url):
    finder_requests = []
    server_state = {
        "Q3001": {
            "label": "Initial Edit Task",
            "action": "Initial edit action",
        },
        "Q3002": {
            "label": "Second Edit Task",
            "action": "Second edit action",
        },
    }

    def make_page_tasks(cursor):
        if cursor == "20":
            specs = [
                ("Q3001", "missing_description", "Description"),
                ("Q3002", "missing_birthdate", "Date of Birth (P569)"),
            ]
        else:
            specs = [
                (f"Q{3100 + i}", "missing_birthdate", "Date of Birth (P569)")
                for i in range(1, 21)
            ]
        tasks = []
        for qid, task_type, property_label in specs:
            state = server_state.get(qid, {})
            task = _task_payload(
                qid=qid,
                label=state.get("label", f"Page One Task {qid}"),
                task_type=task_type,
                message="Missing data",
                action=state.get("action", "Add sourced guidance"),
                property_label=property_label,
                difficulty="beginner",
                hint="Use a reliable source.",
            )
            task["country"] = "Nigeria"
            task["topic"] = "writers"
            if qid == "Q3001":
                task["language"] = "en"
            tasks.append(task)
        return tasks

    async def mock_finder(route):
        parsed = urllib.parse.urlparse(route.request.url)
        params = urllib.parse.parse_qs(parsed.query)
        finder_requests.append(params)
        cursor = params.get("cursor", [None])[0]
        tasks = make_page_tasks(cursor)
        payload = _response_payload(tasks, total=22)
        payload["cursor"] = 20 if cursor == "20" else None
        payload["nextCursor"] = 20 if cursor != "20" else None
        await route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(payload),
        )

    async def mock_edit(route):
        body = route.request.post_data_json
        if body["taskType"] == "missing_description":
            server_state["Q3001"] = {
                "label": "Server Latest Label",
                "action": "Server latest action",
            }
            await route.fulfill(
                status=409,
                content_type="application/json",
                body=json.dumps({
                    "error": "Conflict",
                    "code": "conflict",
                    "outcome": "not_applied",
                    "retryable": False,
                }),
            )
        else:
            await route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps({"status": "saved"}),
            )

    async with playwright_api.async_playwright() as playwright:
        browser = await _launch_browser(playwright)
        try:
            page = await browser.new_page(viewport={"width": 1280, "height": 900})
            page_errors = []
            page.on("pageerror", lambda error: page_errors.append(str(error)))
            await page.route(re.compile(r".*/api/tasks/\?.*"), mock_finder)
            await page.route(re.compile(r".*/api/tasks/edits$"), mock_edit)
            await page.goto(base_url, wait_until="domcontentloaded")
            await page.wait_for_function(
                "document.querySelector('#country').options.length > 0"
            )
            await page.evaluate("""() => {
                const analytics = window.ScoutEditAnalytics;
                analytics.setEditEventRecorder(
                    analytics.createFakeEditEventRecorder()
                );
            }""")
            await page.select_option("#topic", "writers")
            await page.select_option("#type", "missing_description")
            await page.select_option("#difficulty", "beginner")
            await page.select_option("#sort", "title")
            await page.click("#findBtn")
            await page.wait_for_selector("#taskList > li")
            await page.click("#nextPageBtn")
            await page.wait_for_function(
                "document.getElementById('pageStatus').textContent === 'Batch 2'"
            )
            await page.wait_for_function(
                "document.querySelectorAll('#taskList > li').length === 2"
            )
            filters_before = {
                selector: await page.input_value(selector)
                for selector in (
                    "#country", "#topic", "#type", "#difficulty", "#sort"
                )
            }
            context_before = await page.inner_text("#resultsContext")
            count_before = await page.inner_text("#taskCount")

            # Conflict recovery refreshes server results while preserving the
            # editor, filters, sort, cursor history, context, and results page.
            card_conflict = page.locator(
                '#taskList > li[data-task-qid="Q3001"]'
            )
            await card_conflict.locator("[data-task-edit]").click()
            editor_conflict = card_conflict.locator("[data-task-editor]")
            await editor_conflict.wait_for(state="visible")
            await editor_conflict.locator("[data-task-editor-submit]").click()
            form_error = editor_conflict.locator(
                "[data-task-editor-form-error]"
            )
            await form_error.wait_for(state="visible")
            requests_before_conflict = len(finder_requests)
            await editor_conflict.locator("[data-task-editor-reload]").click()
            await page.wait_for_function(
                "document.querySelector("
                "'#taskList > li[data-task-qid=\"Q3001\"] "
                "[data-task-editor]:not([hidden]) input[name=\"label\"]')"
                "?.value === 'Server Latest Label'"
            )
            assert len(finder_requests) == requests_before_conflict + 1
            conflict_refresh = finder_requests[-1]
            assert conflict_refresh["country"] == ["Q1033"]
            assert conflict_refresh["topic"] == ["writers"]
            assert conflict_refresh["type"] == ["missing_description"]
            assert conflict_refresh["difficulty"] == ["beginner"]
            assert conflict_refresh["sort"] == ["title"]
            assert conflict_refresh["cursor"] == ["20"]
            card_conflict_after = page.locator(
                '#taskList > li[data-task-qid="Q3001"]'
            )
            editor_conflict_after = card_conflict_after.locator(
                "[data-task-editor]"
            )
            assert await card_conflict_after.locator(
                ".task-title"
            ).inner_text() == "Server Latest Label"
            assert await editor_conflict_after.is_visible()
            assert await editor_conflict_after.locator(
                'input[name="label"]'
            ).input_value() == "Server Latest Label"
            assert "editor=Q3001%3Amissing_description" in page.url
            assert await page.inner_text("#pageStatus") == "Batch 2"
            assert await page.inner_text("#resultsContext") == context_before
            assert await page.inner_text("#taskCount") == count_before
            assert not await page.is_disabled("#previousPageBtn")
            assert {
                selector: await page.input_value(selector)
                for selector in (
                    "#country", "#topic", "#type", "#difficulty", "#sort"
                )
            } == filters_before
            await page.keyboard.press("Escape")
            await editor_conflict_after.wait_for(state="hidden")
            await page.wait_for_function(
                "!new URLSearchParams(window.location.search).has('editor')"
            )

            # Successful edit refreshes the same filtered page and keeps the
            # updated card, filter/sort/cursor state, and result context.
            card_second = page.locator('#taskList > li[data-task-qid="Q3002"]')
            await card_second.locator("[data-task-edit]").click()
            editor_second = card_second.locator("[data-task-editor]")
            await editor_second.wait_for(state="visible")
            await editor_second.locator('input[name="label"]').fill(
                "Locally Edited Second Task"
            )
            requests_before_save = len(finder_requests)
            await editor_second.locator("[data-task-editor-submit]").click()
            await editor_second.wait_for(state="hidden")
            await page.wait_for_function(
                "!new URLSearchParams(window.location.search).has('editor')"
            )
            assert len(finder_requests) == requests_before_save + 1
            save_refresh = finder_requests[-1]
            assert save_refresh["topic"] == ["writers"]
            assert save_refresh["type"] == ["missing_description"]
            assert save_refresh["difficulty"] == ["beginner"]
            assert save_refresh["sort"] == ["title"]
            assert save_refresh["cursor"] == ["20"]
            card_second_after = page.locator(
                '#taskList > li[data-task-qid="Q3002"]'
            )
            assert await card_second_after.locator(
                ".task-title"
            ).inner_text() == "Locally Edited Second Task"
            assert await page.inner_text("#pageStatus") == "Batch 2"
            assert await page.inner_text("#resultsContext") == context_before
            assert await page.inner_text("#taskCount") == count_before
            assert not await page.is_disabled("#previousPageBtn")
            assert {
                selector: await page.input_value(selector)
                for selector in (
                    "#country", "#topic", "#type", "#difficulty", "#sort"
                )
            } == filters_before
            assert await page.locator(
                "[data-task-editor-status]"
            ).is_visible()
            assert await page.evaluate("""() => {
                const trigger = document.querySelector(
                    '#taskList > li[data-task-qid="Q3002"] [data-task-edit]'
                );
                return document.activeElement === trigger;
            }""")
            assert page_errors == []
        finally:
            await browser.close()


def test_browser_smoke_edit_and_conflict_use_results_refresh(live_server):
    _run_browser_scenario(_edit_refresh_and_conflict_recovery_flow, live_server)
