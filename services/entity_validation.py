"""Check that entity IDs submitted by the inline editors exist on Wikidata."""

import re
import threading
import time

from utils.wikidata_api import WikidataApiError, get_entities

# taskType -> the field in ``changes`` that must name an existing item.
ENTITY_FIELDS = {
    "missing_genre": "genre",
    "missing_place_of_birth": "placeOfBirth",
}
ITEM_ID = re.compile(r"Q[1-9][0-9]{0,18}")

# Per-process cache. Failures are never stored.
FOUND_TTL_SECONDS = 600
NOT_FOUND_TTL_SECONDS = 60
MAX_CACHE_ENTRIES = 1000
_cache = {}  # submitted qid -> (expires_at, canonical qid or None)
_lock = threading.Lock()


class EntityFieldError(ValueError):
    """The contributor has to change this field."""

    def __init__(self, field, code, message):
        super().__init__(message)
        self.field = field
        self.code = code


class EntityLookupUnavailable(Exception):
    """Existence could not be checked; the same request can be retried."""


def clear_cache():
    with _lock:
        _cache.clear()


def _lookup(qid):
    """Return the item's current ID, or None if there is no such item."""
    now = time.monotonic()
    with _lock:
        hit = _cache.get(qid)
    if hit and hit[0] > now:
        return hit[1]

    try:
        # One short attempt: a contributor is waiting for the response.
        entities = get_entities([qid], props="info", attempts=1, timeout=8)
    except WikidataApiError as exc:
        if exc.code != "no-such-entity":
            raise EntityLookupUnavailable() from exc
        entities = {}

    found = qid if qid in entities else next(
        # A merged item comes back under the ID it redirects to.
        (key for key, entity in entities.items()
         if entity.get("redirects", {}).get("from") == qid),
        None,
    )
    ttl = FOUND_TTL_SECONDS if found else NOT_FOUND_TTL_SECONDS
    with _lock:
        if len(_cache) >= MAX_CACHE_ENTRIES:
            _cache.pop(next(iter(_cache)))  # Drop the oldest entry.
        _cache[qid] = (now + ttl, found)
    return found


def validate_edit_entities(edit):
    """Return the edit with its entity ID checked and normalised."""
    field = ENTITY_FIELDS.get(edit["taskType"])
    if field is None:
        return edit

    value = edit["changes"].get(field)
    if value is None or (isinstance(value, str) and not value.strip()):
        raise EntityFieldError(field, "entity_required", "Enter a Wikidata item ID.")
    qid = value.strip().upper() if isinstance(value, str) else ""
    if not ITEM_ID.fullmatch(qid):
        raise EntityFieldError(
            field, "entity_invalid_id", "Enter a Wikidata item ID, such as Q42.")

    found = _lookup(qid)
    if found is None:
        raise EntityFieldError(
            field, "entity_not_found", f"{qid} does not exist on Wikidata.")
    return {**edit, "changes": {**edit["changes"], field: found}}
