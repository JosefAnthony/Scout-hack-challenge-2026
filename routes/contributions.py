"""Recent Wikidata contributions to tasks opened from Scout.

Scout never edits on a user's behalf, so it records which task items a signed-in
editor opens. This page then filters the editor's public Wikidata contributions
down to those items, keeping the history focused on Scout work.
"""

from datetime import datetime
from urllib.parse import quote

import requests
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

from services.i18n import available_languages
from services.cache_service import (
    get_unresolved_tasks_for_qids,
    mark_resolved_after_write,
)
from services.validation_service import filter_open_tasks
from services.preferences_service import (
    get_preferences,
    save_preferences,
)
from services.visit_service import get_visit_map

contributions_routes = Blueprint("contributions", __name__)

WIKIDATA_API_URL = "https://www.wikidata.org/w/api.php"
WIKIDATA_CONTRIBUTIONS_URL = (
    "https://www.wikidata.org/wiki/Special:Contributions/{username}"
)
USER_AGENT = "Scout/1.0 (https://scout.toolforge.org)"
TIMEOUT = 15
PAGE_LIMIT = 500
MAX_PAGES = 5
DISPLAY_LIMIT = 50


def _encode_title(value):
    return quote(value.replace(" ", "_"), safe=":/")


def _page_url(title):
    return f"https://www.wikidata.org/wiki/{_encode_title(title)}"


def _as_datetime(value):
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def _format_timestamp(value):
    parsed = _as_datetime(value)
    if not parsed:
        return value or ""
    return parsed.strftime("%d %b %Y, %H:%M") + " UTC"


def fetch_contributions(
    username,
    visits=None,
    page_limit=PAGE_LIMIT,
    max_pages=MAX_PAGES,
    display_limit=DISPLAY_LIMIT,
):
    """Return recent Wikidata edits, optionally limited to Scout-opened items.

    When ``visits`` is provided, only edits to those QIDs are kept, and edits
    made before the item was first opened from Scout are ignored.
    """
    params = {
        "action": "query",
        "list": "usercontribs",
        "ucuser": username,
        "uclimit": str(page_limit),
        "ucprop": "ids|title|timestamp|comment|size|sizediff",
        "format": "json",
        "formatversion": "2",
    }

    result = []
    for _ in range(max_pages):
        response = requests.get(
            WIKIDATA_API_URL,
            params=dict(params),
            headers={"User-Agent": USER_AGENT},
            timeout=TIMEOUT,
        )
        response.raise_for_status()
        data = response.json() or {}

        items = (data.get("query") or {}).get("usercontribs") or []
        for item in items:
            title = item.get("title") or ""

            if visits is not None:
                if title not in visits:
                    continue
                first_seen = _as_datetime(visits[title])
                changed_at = _as_datetime(item.get("timestamp"))
                if first_seen and changed_at and changed_at < first_seen:
                    continue

            revid = item.get("revid")
            page_url = _page_url(title)
            result.append(
                {
                    "title": title,
                    "page_url": page_url,
                    "diff_url": (
                        f"https://www.wikidata.org/wiki/Special:Diff/{revid}"
                        if revid
                        else page_url
                    ),
                    "timestamp": _format_timestamp(item.get("timestamp")),
                    "comment": item.get("comment") or "",
                    "size": item.get("size"),
                    "sizediff": item.get("sizediff"),
                }
            )
            if len(result) >= display_limit:
                return result

        continuation = data.get("continue")
        if not continuation or not items:
            break
        params.update(continuation)

    return result


def resolve_tasks_from_contributions(items):
    """Resolve cached tasks only when a post-visit edit closed their gaps."""
    qids = list(dict.fromkeys(
        item.get("title", "")
        for item in items
        if item.get("title", "").startswith("Q")
    ))
    if not qids:
        return 0

    try:
        tasks = get_unresolved_tasks_for_qids(qids)
        if not tasks:
            return 0

        _, resolved_keys = filter_open_tasks(tasks)
        if not resolved_keys:
            return 0

        return mark_resolved_after_write(
            resolved_keys,
            write_succeeded=True,
        )
    except Exception:
        current_app.logger.exception(
            "Could not validate contributed Scout tasks"
        )
        return 0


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
    items = []

    if visits:
        try:
            items = fetch_contributions(username, visits=visits)
            resolve_tasks_from_contributions(items)
        except Exception as exc:  # network, HTTP or malformed response
            current_app.logger.warning(
                "Could not load Wikidata contributions for %s: %s", username, exc
            )
            error = (
                "We couldn't load your Wikidata contributions right now. "
                "You can still open your full history on Wikidata."
            )

    preferences = get_preferences(username)
    return render_template(
        "contributions.html",
        username=username,
        contributions=items,
        tracked_count=len(visits),
        error=error,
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
