import pytest
import requests
from routes import contributions as contributions_routes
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
