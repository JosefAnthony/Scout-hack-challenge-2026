"""Recent Wikidata contributions used by Scout's activity views.

Scout never edits on a user's behalf, so these helpers fetch public Wikidata
contributions and optionally filter them to items the editor opened from Scout.
"""

from datetime import datetime
from urllib.parse import quote

import requests

from utils.user_agent import get_user_agent

WIKIDATA_API_URL = "https://www.wikidata.org/w/api.php"
TIMEOUT = 15
PAGE_LIMIT = 500
CONTRIBUTION_PAGE_LIMIT = 50
MAX_PAGES = 5
DISPLAY_LIMIT = 50


class ContinuationExpiredError(ValueError):
    """Raised when Wikidata no longer accepts a contribution continuation."""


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


def _valid_continuation(value):
    return (
        isinstance(value, dict)
        and bool(value)
        and all(
            isinstance(key, str) and isinstance(token, str)
            for key, token in value.items()
        )
    )


def fetch_contribution_page(
    username,
    visits=None,
    page_limit=CONTRIBUTION_PAGE_LIMIT,
    max_pages=MAX_PAGES,
    display_limit=DISPLAY_LIMIT,
    continuation=None,
    start_date=None,
    end_date=None,
):
    """Fetch one bounded, filtered page and return its Wikidata continuation.

    When ``visits`` is provided, only edits to those QIDs are kept, and edits
    made before the item was first opened from Scout are ignored. The returned
    continuation can be passed back in to load the next page without repeating
    edits.

    If ``start_date`` and/or ``end_date`` are provided (ISO 8601 strings),
    only edits within the inclusive range are returned.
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
    if start_date:
        params["ucstart"] = start_date
    if end_date:
        params["ucend"] = end_date
    current_continuation = dict(continuation) if continuation else None
    if current_continuation:
        params.update(current_continuation)

    result = []
    seen_revisions = set()
    for _ in range(max_pages):
        response = requests.get(
            WIKIDATA_API_URL,
            params=dict(params),
            headers={"User-Agent": get_user_agent()},
            timeout=TIMEOUT,
        )
        response.raise_for_status()
        data = response.json() or {}

        api_error = data.get("error")
        if api_error:
            code = api_error.get("code") if isinstance(api_error, dict) else None
            if current_continuation and code in {"badcontinue", "invalidparam"}:
                raise ContinuationExpiredError(
                    "Wikidata no longer accepts this continuation."
                )
            raise ValueError(
                "Wikidata returned an error while loading contributions."
            )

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
            revision_key = str(revid) if revid is not None else None
            if revision_key is not None and revision_key in seen_revisions:
                continue
            if revision_key is not None:
                seen_revisions.add(revision_key)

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

        next_continuation = data.get("continue")
        if not next_continuation:
            return result, None
        if not _valid_continuation(next_continuation):
            raise ValueError("Wikidata returned an invalid continuation.")
        if next_continuation == current_continuation:
            raise ValueError("Wikidata repeated a contribution continuation.")

        current_continuation = next_continuation
        if not items or len(result) >= display_limit:
            break
        params.update(current_continuation)

    return result, current_continuation


def fetch_contributions(
    username,
    visits=None,
    page_limit=PAGE_LIMIT,
    max_pages=MAX_PAGES,
    display_limit=DISPLAY_LIMIT,
    start_date=None,
    end_date=None,
):
    """Return recent Wikidata edits, optionally limited to Scout-opened items.

    When ``visits`` is provided, only edits to those QIDs are kept, and edits
    made before the item was first opened from Scout are ignored.

    If ``start_date`` and/or ``end_date`` are provided (ISO 8601 strings),
    only edits within the inclusive range are returned.
    """
    items, _ = fetch_contribution_page(
        username,
        visits=visits,
        page_limit=page_limit,
        max_pages=max_pages,
        display_limit=display_limit,
        start_date=start_date,
        end_date=end_date,
    )
    return items[:display_limit]


def fetch_all_contributions(
    username,
    visits=None,
    start_date=None,
    end_date=None,
    page_limit=CONTRIBUTION_PAGE_LIMIT,
    max_pages=MAX_PAGES,
):
    """Fetch all contributions for a user, optionally filtered by date and visits.

    Returns all matching contributions without display limit, for export purposes.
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
    if start_date:
        params["ucstart"] = start_date
    if end_date:
        params["ucend"] = end_date

    result = []
    seen_revisions = set()
    current_continuation = None

    for _ in range(max_pages):
        current_params = dict(params)
        if current_continuation:
            current_params.update(current_continuation)

        response = requests.get(
            WIKIDATA_API_URL,
            params=current_params,
            headers={"User-Agent": get_user_agent()},
            timeout=TIMEOUT,
        )
        response.raise_for_status()
        data = response.json() or {}

        api_error = data.get("error")
        if api_error:
            code = api_error.get("code") if isinstance(api_error, dict) else None
            if current_continuation and code in {"badcontinue", "invalidparam"}:
                raise ContinuationExpiredError(
                    "Wikidata no longer accepts this continuation."
                )
            raise ValueError(
                "Wikidata returned an error while loading contributions."
            )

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
            revision_key = str(revid) if revid is not None else None
            if revision_key is not None and revision_key in seen_revisions:
                continue
            if revision_key is not None:
                seen_revisions.add(revision_key)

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

        next_continuation = data.get("continue")
        if not next_continuation:
            break
        if not _valid_continuation(next_continuation):
            raise ValueError("Wikidata returned an invalid continuation.")
        if next_continuation == current_continuation:
            raise ValueError("Wikidata repeated a contribution continuation.")

        current_continuation = next_continuation
        if not items:
            break

    return result
