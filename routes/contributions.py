"""Recent Wikidata contributions to tasks opened from Scout.

Scout never edits on a user's behalf, so it records which task items a signed-in
editor opens. This page then filters the editor's public Wikidata contributions
down to those items, keeping the history focused on Scout work.
"""

import csv
import hashlib
import io
import json
from datetime import datetime

import requests  # Kept module-level so existing tests can patch requests.get.
from flask import (
    Blueprint,
    current_app,
    flash,
    make_response,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from routes.auth import require_login
from services.contributions import (
    WIKIDATA_API_URL,
    ContinuationExpiredError,
    _encode_title,
    fetch_contribution_page,
    fetch_all_contributions,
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


def _parse_iso_date(value):
    """Parse an ISO 8601 date string to a date object.

    Accepts formats like YYYY-MM-DD or full ISO 8601 datetime.
    Returns None for empty/None values.
    Returns date object for valid dates.
    Returns None and the caller handles the error for invalid dates.
    """
    if not value:
        return None
    try:
        # Try parsing as date first
        return datetime.fromisoformat(value).date()
    except ValueError:
        return None


@contributions_routes.route("/contributions")
@require_login
def contributions():
    user = session.get("user")

    username = user.get("username", "")
    visits = get_visit_map(username)
    error = None
    page_notice = None
    items = []
    raw_cursor = request.args.get("cursor")
    raw_start_date = request.args.get("start_date", "")
    raw_end_date = request.args.get("end_date", "")

    # Parse and validate date filters
    start_date = _parse_iso_date(raw_start_date)
    if start_date is None and raw_start_date:
        error = "Invalid start date. Use ISO 8601 format (e.g., 2024-01-15)."
        return render_template(
            "contributions.html",
            username=username,
            contributions=[],
            tracked_count=len(visits),
            error=error,
            page_notice=page_notice,
            next_cursor=None,
            previous_cursor=None,
            retry_cursor=None,
            full_url=WIKIDATA_CONTRIBUTIONS_URL.format(
                username=_encode_title(username)
            ),
            preferences=get_preferences(username),
            available_languages=available_languages(),
            start_date=raw_start_date,
            end_date=raw_end_date,
        ), 400

    end_date = _parse_iso_date(raw_end_date)
    if end_date is None and raw_end_date:
        error = "Invalid end date. Use ISO 8601 format (e.g., 2024-01-15)."
        return render_template(
            "contributions.html",
            username=username,
            contributions=[],
            tracked_count=len(visits),
            error=error,
            page_notice=page_notice,
            next_cursor=None,
            previous_cursor=None,
            retry_cursor=None,
            full_url=WIKIDATA_CONTRIBUTIONS_URL.format(
                username=_encode_title(username)
            ),
            preferences=get_preferences(username),
            available_languages=available_languages(),
            start_date=raw_start_date,
            end_date=raw_end_date,
        ), 400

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
        start_iso = start_date.isoformat() if start_date else None
        end_iso = end_date.isoformat() if end_date else None

        try:
            items, next_continuation = fetch_contribution_page(
                username,
                visits=visits,
                continuation=continuation,
                start_date=start_iso,
                end_date=end_iso,
            )
        except ContinuationExpiredError:
            try:
                items, next_continuation = fetch_contribution_page(
                    username,
                    visits=visits,
                    start_date=start_iso,
                    end_date=end_iso,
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
        start_date=start_date.isoformat() if start_date else "",
        end_date=end_date.isoformat() if end_date else "",
    )


@contributions_routes.route("/contributions/preferences", methods=["POST"])
@require_login
def save_user_preferences():
    user = session.get("user")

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


@contributions_routes.route("/contributions/export")
@require_login
def export_contributions():
    """Export currently displayed contributions as CSV.

    Uses the same filters as the contributions page (date range, task filter).
    Returns CSV with escaped fields. Returns 404 if no rows to export.
    """
    user = session.get("user")
    username = user.get("username", "")
    visits = get_visit_map(username)

    if not visits:
        return "No contributions to export", 404

    # Parse and validate date filters (same logic as contributions page)
    start_date = _parse_iso_date(request.args.get("start_date"))
    if start_date is None and request.args.get("start_date"):
        return "Invalid start date. Use ISO 8601 format (e.g., 2024-01-15).", 400

    end_date = _parse_iso_date(request.args.get("end_date"))
    if end_date is None and request.args.get("end_date"):
        return "Invalid end date. Use ISO 8601 format (e.g., 2024-01-15).", 400

    start_iso = start_date.isoformat() if start_date else None
    end_iso = end_date.isoformat() if end_date else None

    try:
        items = fetch_all_contributions(
            username,
            visits=visits,
            start_date=start_iso,
            end_date=end_iso,
        )
    except Exception as exc:
        current_app.logger.warning(
            "Could not load Wikidata contributions for export for %s: %s",
            username,
            exc,
        )
        return "Could not load contributions for export.", 500

    if not items:
        return "No contributions to export", 404

    # Generate CSV
    output = io.StringIO()
    writer = csv.writer(output)

    # Header
    writer.writerow([
        "Title",
        "Page URL",
        "Diff URL",
        "Timestamp",
        "Comment",
        "Size",
        "Size Diff",
    ])

    for item in items:
        writer.writerow([
            item["title"],
            item["page_url"],
            item["diff_url"],
            item["timestamp"],
            item["comment"],
            item.get("size", ""),
            item.get("sizediff", ""),
        ])

    csv_data = output.getvalue()
    output.close()

    # Stable filename: scout-contributions-<username>-<date>.csv
    date_str = datetime.now().strftime("%Y%m%d")
    safe_username = "".join(c for c in username if c.isalnum() or c in "-_")
    filename = f"scout-contributions-{safe_username}-{date_str}.csv"

    response = make_response(csv_data)
    response.headers["Content-Type"] = "text/csv; charset=utf-8"
    response.headers["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response
