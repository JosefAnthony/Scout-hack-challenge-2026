"""Wikimedia OAuth 2.0 sign-in.

Scout only verifies who an editor is; the consumer is registered with the
"user identity verification" grant, so we never read or edit on their behalf.
The access token is used once to fetch the profile and is not stored in the
session - only the public fields needed by the header are kept.
"""

import os
import secrets
from urllib.parse import urlencode, urlsplit

import requests
from flask import (
    Blueprint,
    current_app,
    redirect,
    render_template,
    request,
    session,
    url_for,
    jsonify,
)

auth_routes = Blueprint("auth", __name__)


@auth_routes.route("/auth/help")
def oauth_help():
    return render_template("oauth_help.html")

AUTHORIZE_URL = "https://meta.wikimedia.org/w/rest.php/oauth2/authorize"
TOKEN_URL = "https://meta.wikimedia.org/w/rest.php/oauth2/access_token"
PROFILE_URL = "https://meta.wikimedia.org/w/rest.php/oauth2/resource/profile"
WIKIDATA_API_URL = "https://www.wikidata.org/w/api.php"
USER_AGENT = "Scout/1.0 (https://scout.toolforge.org)"
TIMEOUT = 15

# The client id is public; the secret must come from the environment.
DEFAULT_CLIENT_ID = "7c2ca2c5f503c0ca3bdcf9e15af46a1c"

# User preferences (non-sensitive, stored in session)
VALID_LOCALES = frozenset({
    "en", "fr", "ha", "ig", "sw", "yo",
    "af", "am", "ar", "ff", "ln", "om", "pt", "rw", "so", "ti", "tw", "wo",
    "xh", "zu",
})
VALID_DENSITIES = frozenset({"compact", "normal", "comfortable"})

DEFAULT_LOCALE = "en"
DEFAULT_DENSITY = "normal"

PREFERENCES_SESSION_KEY = "preferences"


def _get_preferences():
    """Get user preferences from session, with defaults."""
    prefs = session.get(PREFERENCES_SESSION_KEY, {})
    return {
        "locale": prefs.get("locale", DEFAULT_LOCALE),
        "density": prefs.get("density", DEFAULT_DENSITY),
    }


def validate_preferences(data):
    """Validate and normalize preference values."""
    if not isinstance(data, dict):
        raise ValueError("Preferences must be an object")
    locale = data.get("locale", DEFAULT_LOCALE)
    density = data.get("density", DEFAULT_DENSITY)
    if locale not in VALID_LOCALES:
        raise ValueError(f"Invalid locale: {locale}")
    if density not in VALID_DENSITIES:
        raise ValueError(f"Invalid density: {density}")
    return {"locale": locale, "density": density}


def save_preferences(data):
    """Validate and save preferences to session."""
    prefs = validate_preferences(data)
    session[PREFERENCES_SESSION_KEY] = prefs
    session.modified = True
    return prefs


def client_id():
    return os.environ.get("WIKIMEDIA_CLIENT_ID", DEFAULT_CLIENT_ID)


def client_secret():
    return os.environ.get("WIKIMEDIA_CLIENT_SECRET", "")


def oauth_configured():
    """True when both halves of the confidential-client credentials are set."""
    return bool(client_id() and client_secret())


def redirect_uri():
    """The callback registered for this consumer.

    Wikimedia only redirects to the exact URL on the consumer registration
    (this consumer does not allow per-request callbacks), so production must
    set WIKIMEDIA_REDIRECT_URI to https://scout.toolforge.org/auth/callback.
    """
    return os.environ.get("WIKIMEDIA_REDIRECT_URI") or url_for(
        "auth.callback", _external=True
    )


def safe_next(value):
    """Accept only local paths, so ?next= cannot send users off-site."""
    if not value:
        return None
    if not value.startswith("/") or value.startswith("//") or "\\" in value:
        return None
    return value


def post_login_target(next_path):
    """Send home-page logins to the task finder instead of the page top.

    Other destinations (e.g. /campaigns) are returned unchanged. The fragment
    is handled by the browser, which scrolls to the finder once the page loads.
    """
    target = next_path or url_for("home")
    parsed = urlsplit(target)
    if parsed.path in ("", "/") and not parsed.fragment:
        return f"{target}#finder"
    return target


def _fail(reason):
    session.pop("oauth_next", None)
    return redirect(url_for("home", login=reason))


@auth_routes.route("/auth/login")
def login():
    if not oauth_configured():
        current_app.logger.warning(
            "OAuth login requested, but WIKIMEDIA_CLIENT_SECRET is not set."
        )
        return _fail("not-configured")

    state = secrets.token_urlsafe(32)
    session["oauth_state"] = state
    session["oauth_next"] = safe_next(request.args.get("next"))

    params = {
        "response_type": "code",
        "client_id": client_id(),
        "redirect_uri": redirect_uri(),
        "state": state,
    }
    return redirect(f"{AUTHORIZE_URL}?{urlencode(params)}")


def _exchange_code(code):
    response = requests.post(
        TOKEN_URL,
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri(),
        },
        auth=(client_id(), client_secret()),
        headers={"User-Agent": USER_AGENT},
        timeout=TIMEOUT,
    )
    response.raise_for_status()
    token = (response.json() or {}).get("access_token")
    if not token:
        raise ValueError("No access token in the token response")
    return token


def _fetch_profile(token):
    response = requests.get(
        PROFILE_URL,
        headers={"Authorization": f"Bearer {token}", "User-Agent": USER_AGENT},
        timeout=TIMEOUT,
    )
    response.raise_for_status()
    return response.json()


def fetch_wikidata_editcount(username):
    """Return the user's edit count on Wikidata, not the global SUL count.

    The OAuth profile reports the count across all Wikimedia wikis, which is
    misleading in a Wikidata-focused app. The public API is used here instead.
    """
    response = requests.get(
        WIKIDATA_API_URL,
        params={
            "action": "query",
            "list": "users",
            "ususers": username,
            "usprop": "editcount",
            "format": "json",
            "formatversion": "2",
        },
        headers={"User-Agent": USER_AGENT},
        timeout=TIMEOUT,
    )
    response.raise_for_status()
    users = ((response.json() or {}).get("query") or {}).get("users") or []
    if not users or "editcount" not in users[0]:
        return None
    try:
        return int(users[0]["editcount"])
    except (TypeError, ValueError):
        return None


@auth_routes.route("/auth/callback")
def callback():
    error = request.args.get("error")
    if error:
        reason = "denied" if error == "access_denied" else "failed"
        return _fail(reason)

    code = request.args.get("code")
    state = request.args.get("state")
    expected = session.pop("oauth_state", None)

    state_matches = False
    if isinstance(state, str) and isinstance(expected, str):
        try:
            state_matches = secrets.compare_digest(state, expected)
        except TypeError:  # non-ASCII input cannot match a generated token
            state_matches = False

    if not code or not state_matches:
        current_app.logger.warning(
            "OAuth callback rejected: code, state or session state missing."
        )
        return _fail("state")

    try:
        token = _exchange_code(code)
        profile = _fetch_profile(token)
    except Exception as exc:  # network, HTTP or malformed response
        current_app.logger.warning("OAuth callback failed: %s", exc)
        return _fail("failed")

    username = (profile or {}).get("username")
    if not username:
        current_app.logger.warning("OAuth profile did not contain a username.")
        return _fail("failed")

    try:
        editcount = fetch_wikidata_editcount(username)
    except Exception as exc:  # the API is public, but may be unavailable
        current_app.logger.warning(
            "Could not fetch the Wikidata edit count for %s: %s", username, exc
        )
        editcount = None

    session["user"] = {
        "username": username,
        "sub": profile.get("sub"),
        "editcount": editcount,
        "editcount_site": "wikidata",
    }
    return redirect(post_login_target(session.pop("oauth_next", None)))


@auth_routes.route("/auth/preferences", methods=["GET"])
def get_preferences():
    """Get current user preferences."""
    prefs = _get_preferences()
    return jsonify(prefs)


@auth_routes.route("/auth/preferences", methods=["POST"])
def set_preferences():
    """Save user preferences."""
    if "user" not in session:
        return jsonify({"error": "Not authenticated"}), 401
    try:
        data = request.get_json(silent=True) or {}
        prefs = save_preferences(data)
        return jsonify(prefs)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400


@auth_routes.route("/auth/logout", methods=["POST"])
def logout():
    session.pop("user", None)
    session.pop("oauth_state", None)
    session.pop("oauth_next", None)
    return redirect(url_for("home"))
