import pytest
import requests
from routes import contributions as contributions_routes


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


def test_contributions_require_login(client):
    response = client.get("/contributions")

    assert response.status_code == 302
    assert "/auth/login" in response.headers["Location"]
    assert "next=/contributions" in response.headers["Location"]


def test_contributions_render_recent_wikidata_edits(client, monkeypatch):
    def fake_get(url, **kwargs):
        assert url == contributions_routes.WIKIDATA_API_URL
        assert kwargs["params"]["ucuser"] == "Example"
        assert kwargs["params"]["list"] == "usercontribs"
        return FakeResponse(
            {
                "query": {
                    "usercontribs": [
                        {
                            "title": "Q42",
                            "revid": 12345,
                            "timestamp": "2026-11-23T15:51:45Z",
                            "comment": "Added a statement",
                            "sizediff": 42,
                        }
                    ]
                }
            }
        )

    monkeypatch.setattr(contributions_routes.requests, "get", fake_get)
    signed_in(client)

    html = client.get("/contributions").get_data(as_text=True)

    assert "Recent edits by <strong>Example</strong>" in html
    assert "Q42" in html
    assert "23 Nov 2026, 15:51 UTC" in html
    assert "Added a statement" in html
    assert "+42 bytes" in html
    assert "https://www.wikidata.org/wiki/Q42" in html
    assert "https://www.wikidata.org/wiki/Special:Diff/12345" in html
    assert "Full history on Wikidata" in html


def test_contributions_show_a_friendly_error_when_wikidata_fails(client, monkeypatch):
    def fake_get(url, **kwargs):
        raise requests.ConnectionError("Wikidata is unavailable")

    monkeypatch.setattr(contributions_routes.requests, "get", fake_get)
    signed_in(client)

    html = client.get("/contributions").get_data(as_text=True)

    assert "couldn&#39;t load your Wikidata contributions" in html
    assert "Open Wikidata history" in html


def test_contributions_show_an_empty_state(client, monkeypatch):
    monkeypatch.setattr(
        contributions_routes.requests,
        "get",
        lambda url, **kwargs: FakeResponse({"query": {"usercontribs": []}}),
    )
    signed_in(client)

    html = client.get("/contributions").get_data(as_text=True)

    assert "No recent contributions found on Wikidata" in html
