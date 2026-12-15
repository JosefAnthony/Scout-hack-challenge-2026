import html
import re

import pytest
import requests
from routes import contributions as contributions_routes
from services import contributions as contribution_service
from services.contributions import ContinuationExpiredError
from services.visit_service import record_visit


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}")

    def json(self):
        return self._payload


@pytest.fixture
def client(temp_db):
    import app as flask_app

    flask_app.app.config["TESTING"] = True
    with flask_app.app.test_client() as test_client:
        yield test_client


def signed_in(client, username="Example"):
    with client.session_transaction() as session:
        session["user"] = {
            "username": username,
            "sub": 42,
            "editcount": 5088,
            "editcount_site": "wikidata",
        }


def contribution(title, revid, timestamp, comment="", sizediff=1):
    return {
        "title": title,
        "revid": revid,
        "timestamp": timestamp,
        "comment": comment,
        "sizediff": sizediff,
    }


def fake_contributions(*items):
    return FakeResponse({"query": {"usercontribs": list(items)}})


def rendered_contribution(title, revid):
    return {
        "title": title,
        "page_url": f"https://www.wikidata.org/wiki/{title}",
        "diff_url": f"https://www.wikidata.org/wiki/Special:Diff/{revid}",
        "timestamp": "23 Nov 2026, 15:51 UTC",
        "comment": "",
        "size": None,
        "sizediff": 1,
    }


def page_link(html_text, label):
    match = re.search(
        r'<a class="contribution-page-link" href="([^"]+)">'
        + re.escape(label),
        html_text,
    )
    return html.unescape(match.group(1)) if match else None


def test_contributions_require_login(client):
    response = client.get("/contributions")

    assert response.status_code == 302
    assert "/auth/login" in response.headers["Location"]
    assert "next=/contributions" in response.headers["Location"]


def test_contributions_only_show_edits_to_scout_items(client, monkeypatch):
    record_visit("Example", "Q42", first_seen="2026-11-01T00:00:00+00:00")

    def fake_get(url, **kwargs):
        assert url == contributions_routes.WIKIDATA_API_URL
        assert kwargs["params"]["ucuser"] == "Example"
        return fake_contributions(
            contribution(
                "Q42",
                12345,
                "2026-11-23T15:51:45Z",
                comment="Added a statement",
                sizediff=42,
            ),
            contribution("Q5", 999, "2026-11-23T15:51:45Z"),
            contribution("Q42", 111, "2026-10-01T00:00:00Z"),
        )

    monkeypatch.setattr(contributions_routes.requests, "get", fake_get)
    signed_in(client)

    html = client.get("/contributions").get_data(as_text=True)

    assert "Scout has tracked 1 task" in html
    assert "Q42" in html
    assert "23 Nov 2026, 15:51 UTC" in html
    assert "Added a statement" in html
    assert "+42 bytes" in html
    assert "https://www.wikidata.org/wiki/Q42" in html
    assert "https://www.wikidata.org/wiki/Special:Diff/12345" in html
    # Not a Scout task, and an edit made before the task was opened.
    assert ">Q5<" not in html
    assert "Special:Diff/999" not in html
    assert "Special:Diff/111" not in html
    assert "Full history on Wikidata" in html


def test_contribution_page_uses_api_continuation_and_task_filter(monkeypatch):
    calls = []
    responses = [
        FakeResponse({
            "query": {
                "usercontribs": [
                    contribution("Q5", 900, "2026-11-23T15:51:45Z"),
                    contribution("Q42", 12345, "2026-11-23T15:51:45Z"),
                ]
            },
            "continue": {"uccontinue": "page-2", "continue": "-||"},
        }),
        FakeResponse({
            "query": {
                "usercontribs": [
                    contribution("Q42", 12345, "2026-11-23T15:51:45Z"),
                    contribution("Q43", 23456, "2026-11-24T15:51:45Z"),
                ]
            }
        }),
    ]

    def fake_get(url, **kwargs):
        calls.append(kwargs["params"])
        return responses.pop(0)

    monkeypatch.setattr(contribution_service.requests, "get", fake_get)
    visits = {
        "Q42": "2026-11-01T00:00:00+00:00",
        "Q43": "2026-11-01T00:00:00+00:00",
    }

    items, continuation = contribution_service.fetch_contribution_page(
        "Example",
        visits=visits,
        page_limit=2,
        max_pages=2,
        display_limit=2,
    )

    assert [item["title"] for item in items] == ["Q42", "Q43"]
    assert [
        item["diff_url"].rsplit("/", 1)[-1]
        for item in items
    ] == ["12345", "23456"]
    assert continuation is None
    assert calls[1]["uccontinue"] == "page-2"
    assert calls[1]["continue"] == "-||"
    assert all(call["ucuser"] == "Example" for call in calls)


@pytest.mark.parametrize("error_code", ["badcontinue", "invalidparam"])
def test_expired_api_continuation_is_reported(monkeypatch, error_code):
    monkeypatch.setattr(
        contribution_service.requests,
        "get",
        lambda url, **kwargs: FakeResponse({"error": {"code": error_code}}),
    )

    with pytest.raises(ContinuationExpiredError):
        contribution_service.fetch_contribution_page(
            "Example",
            continuation={"uccontinue": "expired-token", "continue": "-||"},
        )


def test_contribution_next_and_previous_pages_keep_the_task_filter(
    client, monkeypatch
):
    record_visit("Example", "Q42", first_seen="2026-11-01T00:00:00+00:00")
    record_visit("Example", "Q43", first_seen="2026-11-01T00:00:00+00:00")
    signed_in(client)
    calls = []

    def fake_fetch(username, visits=None, continuation=None):
        calls.append((username, set(visits), continuation))
        if continuation is None:
            return [rendered_contribution("Q42", 12345)], {
                "uccontinue": "page-2",
                "continue": "-||",
            }
        assert continuation == {"uccontinue": "page-2", "continue": "-||"}
        return [rendered_contribution("Q43", 23456)], {
            "uccontinue": "page-3",
            "continue": "-||",
        }

    monkeypatch.setattr(
        contributions_routes,
        "fetch_contribution_page",
        fake_fetch,
    )

    first_html = client.get("/contributions").get_data(as_text=True)
    next_url = page_link(first_html, "Next page →")
    assert next_url

    second_html = client.get(next_url).get_data(as_text=True)
    previous_url = page_link(second_html, "← Previous page")
    assert previous_url
    assert "Special:Diff/23456" in second_html
    assert "Special:Diff/12345" not in second_html

    first_again = client.get(previous_url).get_data(as_text=True)
    assert "Special:Diff/12345" in first_again
    assert "Special:Diff/23456" not in first_again
    assert calls == [
        ("Example", {"Q42", "Q43"}, None),
        ("Example", {"Q42", "Q43"}, {
            "uccontinue": "page-2",
            "continue": "-||",
        }),
        ("Example", {"Q42", "Q43"}, None),
    ]


def test_contribution_cursor_resets_if_task_filter_changes(client, monkeypatch):
    record_visit("Example", "Q42", first_seen="2026-11-01T00:00:00+00:00")
    signed_in(client)
    calls = []

    def fake_fetch(username, visits=None, continuation=None):
        calls.append((set(visits), continuation))
        return [rendered_contribution("Q42", 12345)], {
            "uccontinue": "page-2",
            "continue": "-||",
        }

    monkeypatch.setattr(
        contributions_routes,
        "fetch_contribution_page",
        fake_fetch,
    )

    first_html = client.get("/contributions").get_data(as_text=True)
    next_url = page_link(first_html, "Next page →")
    assert next_url
    record_visit("Example", "Q43", first_seen="2026-11-02T00:00:00+00:00")

    reset_html = client.get(next_url).get_data(as_text=True)

    assert "Your Scout task filter changed" in reset_html
    assert calls == [
        ({"Q42"}, None),
        ({"Q42", "Q43"}, None),
    ]


def test_invalid_contribution_cursor_resets_to_latest_page(
    client, monkeypatch
):
    record_visit("Example", "Q42", first_seen="2026-11-01T00:00:00+00:00")
    signed_in(client)
    calls = []

    def fake_fetch(username, visits=None, continuation=None):
        calls.append(continuation)
        return [rendered_contribution("Q42", 12345)], None

    monkeypatch.setattr(
        contributions_routes,
        "fetch_contribution_page",
        fake_fetch,
    )

    html_text = client.get("/contributions?cursor=not-a-valid-cursor").get_data(
        as_text=True
    )

    assert calls == [None]
    assert "page link was invalid" in html_text
    assert "Special:Diff/12345" in html_text


def test_expired_wikidata_continuation_restarts_safely(client, monkeypatch):
    record_visit("Example", "Q42", first_seen="2026-11-01T00:00:00+00:00")
    signed_in(client)
    calls = []

    def fake_fetch(username, visits=None, continuation=None):
        calls.append(continuation)
        if continuation:
            raise ContinuationExpiredError("Continuation expired")
        return [rendered_contribution("Q42", 12345)], {
            "uccontinue": "expired-token",
            "continue": "-||",
        }

    monkeypatch.setattr(
        contributions_routes,
        "fetch_contribution_page",
        fake_fetch,
    )

    first_html = client.get("/contributions").get_data(as_text=True)
    next_url = page_link(first_html, "Next page →")
    assert next_url

    restarted_html = client.get(next_url).get_data(as_text=True)

    assert calls == [None, {"uccontinue": "expired-token", "continue": "-||"}, None]
    assert "That Wikidata page token expired" in restarted_html
    assert "Special:Diff/12345" in restarted_html
    assert page_link(restarted_html, "Next page →")


def test_failed_contribution_page_has_retry_and_previous_navigation(
    client, monkeypatch
):
    record_visit("Example", "Q42", first_seen="2026-11-01T00:00:00+00:00")
    signed_in(client)

    def fake_fetch(username, visits=None, continuation=None):
        if continuation:
            raise requests.ConnectionError("Wikidata is unavailable")
        return [rendered_contribution("Q42", 12345)], {
            "uccontinue": "page-2",
            "continue": "-||",
        }

    monkeypatch.setattr(
        contributions_routes,
        "fetch_contribution_page",
        fake_fetch,
    )

    first_html = client.get("/contributions").get_data(as_text=True)
    next_url = page_link(first_html, "Next page →")
    assert next_url

    error_html = client.get(next_url).get_data(as_text=True)

    assert "couldn&#39;t load your Wikidata contributions" in error_html
    assert "Retry this page" in error_html
    assert page_link(error_html, "← Previous page")


def test_contributions_show_an_empty_state_without_scout_visits(client, monkeypatch):
    def fail_get(url, **kwargs):
        raise AssertionError("Wikidata should not be queried without Scout visits")

    monkeypatch.setattr(contributions_routes.requests, "get", fail_get)
    signed_in(client)

    html = client.get("/contributions").get_data(as_text=True)

    assert "No Scout contributions yet" in html
    assert "Open a task from Scout" in html


def test_contributions_show_an_empty_state_when_no_scout_edits_exist(
    client, monkeypatch
):
    record_visit("Example", "Q42", first_seen="2026-11-01T00:00:00+00:00")
    monkeypatch.setattr(
        contributions_routes.requests,
        "get",
        lambda url, **kwargs: fake_contributions(
            contribution("Q5", 999, "2026-11-23T15:51:45Z")
        ),
    )
    signed_in(client)

    html = client.get("/contributions").get_data(as_text=True)

    assert "No edits found yet on the items you opened from Scout" in html


def test_contributions_show_a_friendly_error_when_wikidata_fails(client, monkeypatch):
    record_visit("Example", "Q42", first_seen="2026-11-01T00:00:00+00:00")

    def fake_get(url, **kwargs):
        raise requests.ConnectionError("Wikidata is unavailable")

    monkeypatch.setattr(contributions_routes.requests, "get", fake_get)
    signed_in(client)

    html = client.get("/contributions").get_data(as_text=True)

    assert "couldn&#39;t load your Wikidata contributions" in html
    assert "Open Wikidata history" in html


def test_signed_in_user_can_save_preferences(client, temp_db):
    signed_in(client)

    response = client.post(
        "/contributions/preferences",
        data={"locale": "fr", "task_density": "compact"},
        follow_redirects=True,
    )

    assert response.status_code == 200
    assert b"Preferences saved" in response.data
    assert b'value="compact" selected' in response.data
    assert b'value="fr"' in response.data

    # New client/session should still see saved preference.
    import app as flask_app

    flask_app.app.config["TESTING"] = True
    with flask_app.app.test_client() as second:
        signed_in(second)
        html = second.get("/contributions").get_data(as_text=True)
        assert 'value="compact" selected' in html

    import sqlite3
    conn = sqlite3.connect(temp_db)
    row = conn.execute(
        "SELECT locale, task_density FROM user_preferences WHERE username = ?",
        ("Example",),
    ).fetchone()
    conn.close()
    assert row == ("fr", "compact")


def test_invalid_preferences_are_rejected_and_not_saved(client, temp_db):
    signed_in(client)

    response = client.post(
        "/contributions/preferences",
        data={"locale": "xx-nope", "task_density": "tiny"},
        follow_redirects=True,
    )

    assert response.status_code == 200
    assert b"Please choose a supported language and task display density." in response.data

    import sqlite3
    conn = sqlite3.connect(temp_db)
    row = conn.execute(
        "SELECT COUNT(*) FROM user_preferences WHERE username = ?",
        ("Example",),
    ).fetchone()
    conn.close()
    assert row[0] == 0
