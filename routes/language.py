"""Interface language preference."""

from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from flask import Blueprint, g, redirect, request, session, url_for

from routes.auth import safe_next
from services.i18n import (
    COOKIE_MAX_AGE,
    COOKIE_NAME,
    QUERY_PARAM,
    available_languages,
    get_language,
    normalize_language,
    resolve_language,
    messages_with_prefix,
    translate,
)

language_routes = Blueprint("language", __name__)


def current_language():
    """The interface language code for this request (resolved once)."""
    if "ui_language" not in g:
        g.ui_language = resolve_language(request)
    return g.ui_language


def _without_uselang(path):
    """Drop ?uselang= so it cannot override the language just chosen."""
    parts = urlsplit(path)
    query = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if key != QUERY_PARAM
    ]
    return urlunsplit(("", "", parts.path, urlencode(query), parts.fragment))


@language_routes.route("/language", methods=["POST"])
def set_language():
    target = _without_uselang(safe_next(request.form.get("next")) or url_for("home"))
    response = redirect(target)

    code = normalize_language(request.form.get("lang"))
    if code:
        response.set_cookie(
            COOKIE_NAME,
            code,
            max_age=COOKIE_MAX_AGE,
            secure=request.is_secure,
            httponly=True,
            samesite="Lax",
        )
        user = session.get("user")
        username = user.get("username") if isinstance(user, dict) else None
        if username:
            try:
                from services.preferences_service import get_preferences, save_preferences

                prefs = get_preferences(username)
                if prefs.get("locale") != code:
                    prefs["locale"] = code
                    save_preferences(username, prefs)
                session["preferences"] = prefs
            except Exception:
                pass
    # An unsupported choice leaves the current preference untouched.
    return response


@language_routes.app_context_processor
def inject_language():
    code = current_language()
    return {
        "ui_language": get_language(code),
        "ui_languages": available_languages(),
        "t": lambda key, *params: translate(key, code, *params),
        "edit_messages": messages_with_prefix("scout-edit-", code),
    }


@language_routes.after_app_request
def vary_on_language(response):
    # Pages differ by language preference, so shared caches must not mix them.
    if response.mimetype == "text/html":
        response.vary.add("Cookie")
        response.vary.add("Accept-Language")
    return response
