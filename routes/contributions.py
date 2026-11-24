"""Recent Wikidata contributions for the signed-in editor.

Scout never edits on a user's behalf, so this page shows their public
contribution history from the Wikidata API instead of trying to track edits
locally. The full history is one click away on Wikidata itself.
"""

from datetime import datetime
from urllib.parse import quote

import requests
from flask import (
    Blueprint,
    current_app,
    redirect,
    render_template,
    session,
    url_for,
)

contributions_routes = Blueprint("contributions", __name__)

WIKIDATA_API_URL = "https://www.wikidata.org/w/api.php"
WIKIDATA_CONTRIBUTIONS_URL = (
    "https://www.wikidata.org/wiki/Special:Contributions/{username}"
)
USER_AGENT = "Scout/1.0 (https://scout.toolforge.org)"
TIMEOUT = 15
LIMIT = 50


def _encode_title(value):
    return quote(value.replace(" ", "_"), safe=":/")


def _page_url(title):
    return f"https://www.wikidata.org/wiki/{_encode_title(title)}"


def _format_timestamp(value):
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, TypeError, ValueError):
        return value or ""
    return parsed.strftime("%d %b %Y, %H:%M") + " UTC"


def fetch_contributions(username, limit=LIMIT):
    """Return the user's most recent Wikidata edits, newest first."""
    response = requests.get(
        WIKIDATA_API_URL,
        params={
            "action": "query",
            "list": "usercontribs",
            "ucuser": username,
            "uclimit": str(limit),
            "ucprop": "ids|title|timestamp|comment|size|sizediff",
            "format": "json",
            "formatversion": "2",
        },
        headers={"User-Agent": USER_AGENT},
        timeout=TIMEOUT,
    )
    response.raise_for_status()

    items = ((response.json() or {}).get("query") or {}).get("usercontribs") or []
    result = []
    for item in items:
        title = item.get("title") or ""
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
    return result


@contributions_routes.route("/contributions")
def contributions():
    user = session.get("user")
    if not user:
        return redirect(
            url_for("auth.login", next=url_for("contributions.contributions"))
        )

    username = user.get("username", "")
    error = None
    try:
        items = fetch_contributions(username)
    except Exception as exc:  # network, HTTP or malformed response
        current_app.logger.warning(
            "Could not load Wikidata contributions for %s: %s", username, exc
        )
        items = []
        error = (
            "We couldn't load your Wikidata contributions right now. "
            "You can still open your full history on Wikidata."
        )

    return render_template(
        "contributions.html",
        username=username,
        contributions=items,
        error=error,
        full_url=WIKIDATA_CONTRIBUTIONS_URL.format(
            username=_encode_title(username)
        ),
    )
