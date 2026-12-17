import re
from urllib.parse import parse_qs, urlparse

import pytest
import requests
from routes import auth as auth_routes

CALLBACK = "https://scout.toolforge.org/auth/callback"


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


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setenv("WIKIMEDIA_CLIENT_SECRET", "test-secret")
    monkeypatch.setenv("WIKIMEDIA_REDIRECT_URI", CALLBACK)


def test_login_redirects_to_wikimedia_with_state(client, configured):
    response = client.get("/auth/login?next=/campaigns")

    assert response.status_code == 302
    location = urlparse(response.headers["Location"])
    query = parse_qs(location.query)

    assert location.netloc == "meta.wikimedia.org"
    assert location.path == "/w/rest.php/oauth2/authorize"
    assert query["response_type"] == ["code"]
    assert query["client_id"] == [auth_routes.client_id()]
    assert query["redirect_uri"] == [CALLBACK]
    state = query["state"][0]
    assert len(state) >= 20

    with client.session_transaction() as session:
        assert session["oauth_state"] == state
        assert session["oauth_next"] == "/campaigns"


def test_oauth_help_explains_identity_scope_and_stored_fields(client):
    response = client.get("/auth/help")

    assert response.status_code == 200
    assert b"Identity verification only" in response.data
    assert b"username" in response.data
    assert b"editcount" in response.data
    assert b"does not allow Scout to edit Wikidata" in response.data


def test_login_is_refused_when_no_secret_is_configured(client, monkeypatch):
    monkeypatch.delenv("WIKIMEDIA_CLIENT_SECRET", raising=False)

    response = client.get("/auth/login")

    assert response.status_code == 302
    assert "login=not-configured" in response.headers["Location"]
    with client.session_transaction() as session:
        assert "oauth_state" not in session


def test_next_cannot_leave_the_site(client, configured):
    client.get("/auth/login?next=https://evil.example/steal")
    with client.session_transaction() as session:
        assert session["oauth_next"] is None

    client.get("/auth/login?next=//evil.example")
    with client.session_transaction() as session:
        assert session["oauth_next"] is None


def test_callback_signs_the_user_in_and_returns_to_next(client, configured, monkeypatch):
    posted = {}

    def fake_post(url, **kwargs):
        posted["url"] = url
        posted["kwargs"] = kwargs
        return FakeResponse({"access_token": "token-123"})

    def fake_get(url, **kwargs):
        if url == auth_routes.WIKIDATA_API_URL:
            assert kwargs["params"]["ususers"] == "Example"
            return FakeResponse(
                {"query": {"users": [{"name": "Example", "editcount": 5088}]}}
            )
        assert kwargs["headers"]["Authorization"] == "Bearer token-123"
        return FakeResponse({"username": "Example", "sub": 42, "editcount": 559})

    monkeypatch.setattr(auth_routes.requests, "post", fake_post)
    monkeypatch.setattr(auth_routes.requests, "get", fake_get)

    with client.session_transaction() as session:
        session["oauth_state"] = "state-1"
        session["oauth_next"] = "/campaigns"

    response = client.get("/auth/callback?code=abc&state=state-1")

    assert response.status_code == 302
    assert response.headers["Location"].endswith("/campaigns")
    assert posted["url"] == auth_routes.TOKEN_URL
    assert posted["kwargs"]["auth"] == (auth_routes.client_id(), "test-secret")
    assert posted["kwargs"]["data"]["code"] == "abc"
    assert posted["kwargs"]["data"]["redirect_uri"] == CALLBACK

    with client.session_transaction() as session:
        assert session["user"] == {
            "username": "Example",
            "sub": 42,
            "editcount": 5088,
            "editcount_site": "wikidata",
        }
        assert "oauth_state" not in session


def test_fetch_wikidata_editcount_reads_the_public_api(monkeypatch):
    def fake_get(url, **kwargs):
        assert url == auth_routes.WIKIDATA_API_URL
        assert kwargs["params"]["ususers"] == "Example"
        assert kwargs["params"]["usprop"] == "editcount"
        return FakeResponse({"query": {"users": [{"name": "Example", "editcount": 5088}]}})

    monkeypatch.setattr(auth_routes.requests, "get", fake_get)

    assert auth_routes.fetch_wikidata_editcount("Example") == 5088


def test_callback_signs_in_when_wikidata_count_is_unavailable(
    client, configured, monkeypatch
):
    monkeypatch.setattr(
        auth_routes.requests,
        "post",
        lambda url, **kwargs: FakeResponse({"access_token": "token-123"}),
    )

    def fake_get(url, **kwargs):
        if url == auth_routes.WIKIDATA_API_URL:
            raise requests.ConnectionError("Wikidata is unavailable")
        return FakeResponse({"username": "Example", "sub": 42, "editcount": 559})

    monkeypatch.setattr(auth_routes.requests, "get", fake_get)

    with client.session_transaction() as session:
        session["oauth_state"] = "state-1"

    response = client.get("/auth/callback?code=abc&state=state-1")

    assert response.status_code == 302
    with client.session_transaction() as session:
        assert session["user"]["username"] == "Example"
        assert session["user"]["editcount"] is None
        assert session["user"]["editcount_site"] == "wikidata"


@pytest.mark.parametrize(
    "saved_next, expected",
    [
        (None, "/#finder"),
        ("/", "/#finder"),
        ("/?campaign=wiki_gap", "/?campaign=wiki_gap#finder"),
        ("/#campaigns", "/#campaigns"),
    ],
    ids=["no-next", "home-next", "home-next-with-query", "explicit-anchor"],
)
def test_callback_lands_home_logins_on_the_task_finder(
    client, configured, monkeypatch, saved_next, expected
):
    monkeypatch.setattr(
        auth_routes.requests, "post", lambda url, **kwargs: FakeResponse({"access_token": "token-123"})
    )
    def fake_get(url, **kwargs):
        if url == auth_routes.WIKIDATA_API_URL:
            return FakeResponse({"query": {"users": [{"editcount": 5088}]}})
        return FakeResponse({"username": "Example", "sub": 42, "editcount": 559})

    monkeypatch.setattr(auth_routes.requests, "get", fake_get)

    with client.session_transaction() as session:
        session["oauth_state"] = "state-1"
        if saved_next is not None:
            session["oauth_next"] = saved_next

    response = client.get("/auth/callback?code=abc&state=state-1")

    assert response.status_code == 302
    assert response.headers["Location"] == expected


def test_callback_rejects_a_mismatched_state(client, configured):
    with client.session_transaction() as session:
        session["oauth_state"] = "expected"

    response = client.get("/auth/callback?code=abc&state=wrong")

    assert response.status_code == 302
    assert "login=state" in response.headers["Location"]
    with client.session_transaction() as session:
        assert "user" not in session


def test_callback_rejects_a_missing_state(client, configured):
    response = client.get("/auth/callback?code=abc")

    assert response.status_code == 302
    assert "login=state" in response.headers["Location"]


def test_callback_rejects_a_non_ascii_state_without_erroring(client, configured):
    with client.session_transaction() as session:
        session["oauth_state"] = "expected"

    response = client.get("/auth/callback?code=abc&state=st%C3%A9te")

    assert response.status_code == 302
    assert "login=state" in response.headers["Location"]
    with client.session_transaction() as session:
        assert "user" not in session


def test_callback_reports_a_denied_authorisation(client):
    response = client.get("/auth/callback?error=access_denied")

    assert response.status_code == 302
    assert "login=denied" in response.headers["Location"]


def test_callback_fails_cleanly_when_the_token_exchange_fails(client, configured, monkeypatch):
    monkeypatch.setattr(
        auth_routes.requests, "post", lambda url, **kwargs: FakeResponse({})
    )

    with client.session_transaction() as session:
        session["oauth_state"] = "state-1"

    response = client.get("/auth/callback?code=abc&state=state-1")

    assert response.status_code == 302
    assert "login=failed" in response.headers["Location"]
    with client.session_transaction() as session:
        assert "user" not in session


def test_logout_clears_the_user(client):
    with client.session_transaction() as session:
        session["user"] = {"username": "Example"}

    response = client.post("/auth/logout")

    assert response.status_code == 302
    with client.session_transaction() as session:
        assert "user" not in session


def test_logout_is_post_only(client):
    assert client.get("/auth/logout").status_code == 405


def test_home_shows_the_signed_in_account_in_the_header(client):
    with client.session_transaction() as session:
        session["user"] = {
            "username": "Example",
            "sub": 42,
            "editcount": 12345,
            "editcount_site": "wikidata",
        }

    html = client.get("/").get_data(as_text=True)

    assert "user-chip" in html
    assert "12,345 edits" in html
    assert 'href="/contributions"' in html
    assert "Log out" in html
    assert "Welcome back" not in html
    assert "/auth/login" not in html


def test_header_account_uses_the_singular_for_one_edit(client):
    with client.session_transaction() as session:
        session["user"] = {
            "username": "Example",
            "sub": 42,
            "editcount": 1,
            "editcount_site": "wikidata",
        }

    html = client.get("/").get_data(as_text=True)

    assert re.search(r"1 edit\s*</span>", html)


def test_home_does_not_greet_signed_out_visitors(client):
    html = client.get("/").get_data(as_text=True)

    assert "Welcome back" not in html
    assert "user-chip" not in html
    assert 'href="/contributions"' not in html
    assert "/auth/login" in html


def test_campaigns_page_uses_the_same_account_chip(client):
    with client.session_transaction() as session:
        session["user"] = {
            "username": "Example",
            "sub": 42,
            "editcount": 7,
            "editcount_site": "wikidata",
        }

    html = client.get("/campaigns").get_data(as_text=True)

    assert "user-chip" in html
    assert "7 edits" in html
    assert 'href="/contributions"' in html
    assert "Log out" in html


def test_home_and_campaign_pages_share_signed_out_navigation(client):
    for path in ("/", "/campaigns"):
        html = client.get(path).get_data(as_text=True)

        assert 'href="/campaigns"' in html
        assert "/auth/login" in html


def test_home_upgrades_a_legacy_global_edit_count(client, monkeypatch):
    monkeypatch.setattr("app.fetch_wikidata_editcount", lambda username: 5088)

    with client.session_transaction() as session:
        # Sessions created before the switch stored the global SUL count.
        session["user"] = {"username": "Example", "sub": 42, "editcount": 559}

    html = client.get("/").get_data(as_text=True)

    assert "5,088" in html
    assert "559" not in html
    with client.session_transaction() as session:
        assert session["user"]["editcount"] == 5088
        assert session["user"]["editcount_site"] == "wikidata"


def test_preferences_are_not_stored_in_oauth_session(client, configured, monkeypatch):
    monkeypatch.setattr(auth_routes, "client_secret", lambda: "test-secret")
    monkeypatch.setattr(auth_routes, "redirect_uri", lambda: CALLBACK)
    monkeypatch.setattr(auth_routes.requests, "post", lambda url, **kwargs: FakeResponse(
        {"access_token": "token-123", "token_type": "Bearer"}
    ))
    monkeypatch.setattr(auth_routes.requests, "get", lambda url, **kwargs: FakeResponse(
        {"username": "Example", "sub": 12345}
    ))
    monkeypatch.setattr(auth_routes, "fetch_wikidata_editcount", lambda username: 5088)

    with client.session_transaction() as session:
        session["oauth_state"] = "state-1"
        session["oauth_next"] = "/contributions"

    response = client.get("/auth/callback?code=abc&state=state-1")
    assert response.status_code == 302
    with client.session_transaction() as session:
        assert session["user"]["username"] == "Example"
        assert "access_token" not in str(session)
        assert "token-123" not in str(session)
        assert session.get("preferences") == {"locale": "en", "task_density": "comfortable"}


def test_require_login_redirects_to_login_with_current_path(client):
    """Expired sessions redirect to login preserving the original destination."""
    response = client.get("/contributions?foo=bar")

    assert response.status_code == 302
    location = response.headers["Location"]
    assert "/auth/login" in location
    assert "next=/contributions?foo%3Dbar" in location


def test_require_login_allows_signed_in_users(client):
    """Valid sessions proceed to the protected view."""
    with client.session_transaction() as session:
        session["user"] = {"username": "Example", "sub": 42}

    response = client.get("/contributions")

    assert response.status_code == 200


def test_current_path_returns_full_path_with_query(client):
    """current_path captures the full request path including query string."""
    with client.session_transaction() as session:
        session["user"] = {"username": "Example", "sub": 42}

    response = client.get("/campaigns?status=published&search=test")

    assert response.status_code == 200
@pytest.mark.parametrize("path", ["/", "/auth/help", "/campaigns", "/contributions"])
def test_signed_in_pages_have_accessible_navigation(temp_db, path):
    import app as flask_app

    flask_app.app.config["TESTING"] = True
    with flask_app.app.test_client() as client:
        with client.session_transaction() as session:
            session["user"] = {"username": "Ada", "editcount": 3}
        body = client.get(path).get_data(as_text=True)

    assert 'class="skip-link" href="#main-content"' in body
    assert 'id="main-content" tabindex="-1"' in body
    assert '<span class="sr-only">, Your Wikidata user page</span>' in body
