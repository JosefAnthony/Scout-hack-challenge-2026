"""Recent Wikidata contributions to tasks opened from Scout.

Scout never edits on a user's behalf, so it records which task items a signed-in
editor opens. This page then filters the editor's public Wikidata contributions
down to those items, keeping the history focused on Scout work.
"""

import hashlib
import json

import requests  # Kept module-level so existing tests can patch requests.get.
from flask import (
    Blueprint,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from services.contributions import (
    WIKIDATA_API_URL,
    ContinuationExpiredError,
    _encode_title,
    fetch_contribution_page,
)
from services.i18n import available_languages
from services.preferences_service import (
    get_preferences,
    save_preferences,
)
from services.visit_service import get_visit_map

contributions_routes = Blueprint("contributions", __name__)

WIKIDATA_CONTRIBUTIONS_URL = (
    "https://www.wikidata.org/wiki/Special:Contributions/{username}"
)
CURSOR_SALT = "scout-wikidata-contributions"
CURSOR_MAX_AGE_SECONDS = 60 * 60
MAX_CURSOR_HISTORY = 20
MAX_CURSOR_LENGTH = 16_384


def _visits_fingerprint(visits):
    serialized = json.dumps(sorted(visits.items()), separators=(",", ":"))
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def _cursor_serializer():
    return URLSafeTimedSerializer(current_app.secret_key, salt=CURSOR_SALT)


def _is_continuation(value):
    return (
        isinstance(value, dict)
        and bool(value)
        and all(
            isinstance(key, str) and isinstance(token, str)
            for key, token in value.items()
        )
    )


def _encode_cursor(username, visits, continuation, history):
    payload = {
        "username": username,
        "visits": _visits_fingerprint(visits),
        "continuation": continuation,
        "history": history[-MAX_CURSOR_HISTORY:],
    }
    return _cursor_serializer().dumps(payload)


def _decode_cursor(token, username, visits):
    initial_state = {"continuation": None, "history": []}
    if not token:
        return initial_state, None, True
    if len(token) > MAX_CURSOR_LENGTH:
        return initial_state, "The page link was invalid. Showing recent edits.", False

    try:
        payload = _cursor_serializer().loads(
            token,
            max_age=CURSOR_MAX_AGE_SECONDS,
        )
    except SignatureExpired:
        return initial_state, "The page link expired. Showing recent edits.", False
    except BadSignature:
        return initial_state, "The page link was invalid. Showing recent edits.", False

    if not isinstance(payload, dict) or payload.get("username") != username:
        return initial_state, "The page link was invalid. Showing recent edits.", False
    if payload.get("visits") != _visits_fingerprint(visits):
        return (
            initial_state,
            "Your Scout task filter changed. Showing recent edits for your current tasks.",
            False,
        )

    continuation = payload.get("continuation")
    history = payload.get("history")
    if (
        (continuation is not None and not _is_continuation(continuation))
        or not isinstance(history, list)
        or len(history) > MAX_CURSOR_HISTORY
        or any(
            entry is not None and not _is_continuation(entry)
            for entry in history
        )
    ):
        return initial_state, "The page link was invalid. Showing recent edits.", False

    return {"continuation": continuation, "history": history}, None, True


def _previous_cursor(username, visits, history):
    if not history:
        return None
    return _encode_cursor(username, visits, history[-1], history[:-1])


@contributions_routes.route("/contributions")
def contributions():
    user = session.get("user")
    if not user:
        return redirect(
            url_for("auth.login", next=url_for("contributions.contributions"))
        )

    username = user.get("username", "")
    visits = get_visit_map(username)
    error = None
    page_notice = None
    items = []
    raw_cursor = request.args.get("cursor")
    cursor_state, page_notice, cursor_valid = _decode_cursor(
        raw_cursor,
        username,
        visits,
    )
    continuation = cursor_state["continuation"]
    history = cursor_state["history"]
    previous_cursor = _previous_cursor(username, visits, history)
    next_cursor = None
    retry_cursor = raw_cursor if raw_cursor and cursor_valid else None

    if visits:
        try:
            items, next_continuation = fetch_contribution_page(
                username,
                visits=visits,
                continuation=continuation,
            )
        except ContinuationExpiredError:
            try:
                items, next_continuation = fetch_contribution_page(
                    username,
                    visits=visits,
                )
            except Exception as exc:
                current_app.logger.warning(
                    "Could not reload Wikidata contributions for %s: %s",
                    username,
                    exc,
                )
                error = (
                    "We couldn't load your Wikidata contributions right now. "
                    "You can still open your full history on Wikidata."
                )
            else:
                history = []
                continuation = None
                previous_cursor = None
                retry_cursor = None
                page_notice = (
                    "That Wikidata page token expired. Showing recent edits "
                    "again; your Scout task filter is unchanged."
                )
        except Exception as exc:  # network, HTTP or malformed response
            current_app.logger.warning(
                "Could not load Wikidata contributions for %s: %s", username, exc
            )
            error = (
                "We couldn't load your Wikidata contributions right now. "
                "You can still open your full history on Wikidata."
            )

        if error is None and next_continuation:
            next_history = (history + [continuation])[-MAX_CURSOR_HISTORY:]
            next_cursor = _encode_cursor(
                username,
                visits,
                next_continuation,
                next_history,
            )

    preferences = get_preferences(username)
    return render_template(
        "contributions.html",
        username=username,
        contributions=items,
        tracked_count=len(visits),
        error=error,
        page_notice=page_notice,
        next_cursor=next_cursor,
        previous_cursor=previous_cursor,
        retry_cursor=retry_cursor,
        full_url=WIKIDATA_CONTRIBUTIONS_URL.format(
            username=_encode_title(username)
        ),
        preferences=preferences,
        available_languages=available_languages(),
    )


@contributions_routes.route("/contributions/preferences", methods=["POST"])
def save_user_preferences():
    user = session.get("user")
    if not user:
        return redirect(
            url_for("auth.login", next=url_for("contributions.contributions"))
        )

    username = user.get("username", "")
    try:
        prefs = save_preferences(
            username,
            {
                "locale": request.form.get("locale"),
                "task_density": request.form.get("task_density"),
            },
        )
    except ValueError:
        flash("Please choose a supported language and task display density.", "error")
        return redirect(url_for("contributions.contributions"))

    session["preferences"] = prefs
    response = redirect(url_for("contributions.contributions"))
    # Keep the existing language cookie in sync with the saved locale preference.
    response.set_cookie(
        "scout_lang",
        prefs["locale"],
        max_age=60 * 60 * 24 * 365,
        secure=request.is_secure,
        httponly=True,
        samesite="Lax",
    )
    flash("Preferences saved.", "success")
    return response
