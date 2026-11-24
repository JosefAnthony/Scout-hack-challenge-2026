"""Check whether cached tasks still represent real Wikidata gaps.

wbgetentities can validate 50 items in one request, so this is cheap enough to
run both in the scheduled job and for the page being shown to a user. The same
response also supplies the English label, replacing the expensive label service
that was removed from the SPARQL queries.
"""

import logging
import time

from utils.wikidata_api import WikidataApiError, get_entities

logger = logging.getLogger(__name__)

MEMO_TTL_SECONDS = 600
_memo = {}
_label_memo = {}


def _label_from_entity(qid, entity):
    """Prefer the English label; a QID is better than 'No label'."""
    labels = (entity or {}).get("labels", {}) or {}
    english = labels.get("en") or {}
    value = str(english.get("value") or "").strip()
    return value or qid


def _needs_label(task, now):
    """Return True unless the task already has a real (or memoized) label."""
    label = task.get("label")
    qid = task["qid"]
    # A QID placeholder is not a label. It is saved when the Wikidata API is
    # unavailable during discovery, so the page must keep trying to hydrate it.
    if label and label not in ("No label", qid):
        return False

    hit = _label_memo.get(qid)
    if hit and now - hit[0] < MEMO_TTL_SECONDS:
        task["label"] = hit[1] or qid
        return False
    return True


def gap_is_open(task, entity):
    """Return True when the task's gap is still present on the Wikidata item."""
    kind = task.get("taskType")
    claims = entity.get("claims", {}) or {}

    if kind == "missing_birthdate":
        return not claims.get("P569")
    if kind == "missing_genre":
        return not claims.get("P136")
    if kind == "missing_description":
        return not (entity.get("descriptions", {}) or {}).get("en")
    if kind == "missing_reference":
        statements = claims.get("P27", []) or []
        return any(not statement.get("references") for statement in statements)

    # Unknown task types are kept so they are not silently dropped.
    return True


def filter_open_tasks(tasks, memoized=False):
    """Return ``(open_tasks, resolved_keys)`` and hydrate missing labels.

    Validation failures fail open: cached tasks are shown rather than hiding
    everything because the Wikidata API is temporarily unavailable. In that
    case labels fall back to the QID instead of the old "No label" placeholder.
    """
    if not tasks:
        return [], []

    now = time.time()
    cached, pending = {}, []

    for task in tasks:
        key = (task["qid"], task.get("taskType"))
        hit = _memo.get(key) if memoized else None
        if hit and now - hit[0] < MEMO_TTL_SECONDS:
            cached[key] = hit[1]
        else:
            pending.append(task)

    needs_labels = [task for task in tasks if _needs_label(task, now)]
    qids = list(dict.fromkeys(
        [task["qid"] for task in pending]
        + [task["qid"] for task in needs_labels]
    ))

    entities = {}
    api_failed = False
    if qids:
        try:
            entities = get_entities(qids)
        except WikidataApiError as e:
            logger.warning("Validation failed — keeping cached tasks. %s", e)
            api_failed = True

    fresh = {}
    for task in pending:
        if api_failed:
            is_open = True
        else:
            entity = entities.get(task["qid"])
            is_open = True if entity is None else gap_is_open(task, entity)
        fresh[(task["qid"], task.get("taskType"))] = is_open

    for task in needs_labels:
        label = _label_from_entity(task["qid"], entities.get(task["qid"]))
        task["label"] = label
        if memoized and not api_failed:
            _label_memo[task["qid"]] = (now, label)

    if memoized:
        for key, is_open in fresh.items():
            _memo[key] = (now, is_open)

    results = {**cached, **fresh}
    open_tasks = [
        task for task in tasks
        if results.get((task["qid"], task.get("taskType")), True)
    ]
    resolved = [
        key for key, is_open in results.items() if not is_open
    ]

    return open_tasks, resolved


def clear_memo():
    _memo.clear()
    _label_memo.clear()
