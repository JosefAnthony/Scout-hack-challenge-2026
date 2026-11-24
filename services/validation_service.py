"""Check whether cached tasks still represent real Wikidata gaps.

wbgetentities can validate 50 items in one request, so this is cheap enough to
run both in the scheduled job and for the page being shown to a user.
"""

import logging
import time

from utils.wikidata_api import WikidataApiError, get_entities

logger = logging.getLogger(__name__)

MEMO_TTL_SECONDS = 600
_memo = {}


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
    """Return ``(open_tasks, resolved_keys)``.

    Validation failures fail open: cached tasks are shown rather than hiding
    everything because the Wikidata API is temporarily unavailable.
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

    fresh = {}
    if pending:
        try:
            qids = list(dict.fromkeys(task["qid"] for task in pending))
            entities = get_entities(qids)
        except WikidataApiError as e:
            logger.warning("Validation failed — keeping cached tasks. %s", e)
            for task in pending:
                fresh[(task["qid"], task.get("taskType"))] = True
        else:
            for task in pending:
                entity = entities.get(task["qid"])
                is_open = True if entity is None else gap_is_open(task, entity)
                fresh[(task["qid"], task.get("taskType"))] = is_open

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
