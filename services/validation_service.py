"""Check whether cached tasks still represent real Wikidata gaps.

wbgetentities can validate 50 items in one request, so this is cheap enough to
run both in the scheduled job and for the page being shown to a user. The same
response also supplies item labels, replacing the expensive label service that
was removed from the SPARQL queries.

Labels are hydrated in the requested language through a deterministic chain
(see ``label_language_chain``): the selected language, then Wikidata's
language-neutral "mul" label, then English. If the item cannot be fetched the
stored label is kept, and the QID is the last resort. Each task records the
language its label came from in ``labelLanguage`` (``None`` when unknown).
"""

import logging
import time

from services.property_catalog import (
    DEFAULT_LABEL_LANGUAGE,
    POOL_LANGUAGE,
    entity_languages,
    gap_language,
    is_gap_open,
    label_language_chain,
)
from services.task_edit_service import entity_revision, relevant_state
from utils.wikidata_api import get_entities

logger = logging.getLogger(__name__)

MEMO_TTL_SECONDS = 600
_memo = {}  # (qid, task_type, gap_language) -> (timestamp, is_open)
_label_memo = {}  # (qid, language) -> (timestamp, label, label_language)

PLACEHOLDER_LABELS = ("No label",)


def label_from_entity(entity, chain):
    """Return ``(label, language)`` for the first language in ``chain``."""
    labels = (entity or {}).get("labels", {}) or {}
    for code in chain:
        value = str((labels.get(code) or {}).get("value") or "").strip()
        if value:
            return value, code
    return None, None


def _has_stored_label(task):
    label = task.get("label")
    return bool(label) and label != task["qid"] and label not in PLACEHOLDER_LABELS


def _apply_label(task, label, label_language):
    task["label"] = label or task["qid"]
    task["labelLanguage"] = label_language if label else None


def _apply_memoized_label(task, language, now):
    """Use a fresh memoized label; return False when it must be fetched."""
    hit = _label_memo.get((task["qid"], language))
    if hit and now - hit[0] < MEMO_TTL_SECONDS:
        _apply_label(task, hit[1], hit[2])
        return True
    return False


def _hydrate_labels(tasks, entities, chain, language, now, memoize):
    for task in tasks:
        entity = entities.get(task["qid"])
        if entity is None:
            # Unknown item or API failure: keep what discovery stored.
            if _has_stored_label(task):
                task.setdefault("labelLanguage", None)
            else:
                _apply_label(task, None, None)
            continue

        label, label_language = label_from_entity(entity, chain)
        _apply_label(task, label, label_language)
        if memoize:
            _label_memo[(task["qid"], language)] = (now, label, label_language)


def gap_is_open(task, entity, language=None):
    """Return True when the task's gap is still present on the Wikidata item."""
    return is_gap_open(task.get("taskType"), entity, language)


def _resolves_pool_row(checked_language):
    return checked_language is None or checked_language == POOL_LANGUAGE


def filter_open_tasks(tasks, memoized=False, language=None, return_metadata=False):
    """Return open tasks, resolved keys, and optional fallback metadata.

    Labels use ``language`` (a configured label language; the server default
    when omitted) with the fallback chain described in the module docstring.

    Validation failures fail open: cached tasks are shown rather than hiding
    everything because the Wikidata API is temporarily unavailable. In that
    case stored labels are kept and missing ones fall back to the QID. When
    ``return_metadata`` is true, a safe metadata dict reports whether gap
    validation or label hydration failed open; exception details stay in logs.
    """
    metadata = {
        "labelHydrationFallback": False,
        "gapValidationFallback": False,
    }
    if not tasks:
        if return_metadata:
            return [], [], metadata
        return [], []

    language = language or DEFAULT_LABEL_LANGUAGE
    chain = label_language_chain(language)
    now = time.time()
    cached, pending = {}, []

    checked = set()
    for task in tasks:
        key = (task["qid"], task.get("taskType"))
        memo_key = (key[0], key[1], gap_language(key[1], chain[0]))
        hit = _memo.get(memo_key) if memoized else None
        if hit and now - hit[0] < MEMO_TTL_SECONDS:
            cached[key] = hit[1]
            checked.add(key)
        else:
            pending.append(task)

    needs_labels = [
        task for task in tasks
        if not (memoized and _apply_memoized_label(task, chain[0], now))
    ]
    qids = list(dict.fromkeys(
        [task["qid"] for task in pending]
        + [task["qid"] for task in needs_labels]
    ))

    entities = {}
    api_failed = False
    if qids:
        try:
            entities = get_entities(qids, languages="|".join(entity_languages(chain[0])))
        except Exception as exc:
            if pending:
                logger.warning(
                    "gap_validation_failed_open exception_type=%s",
                    type(exc).__name__,
                )
                metadata["gapValidationFallback"] = True
            if needs_labels:
                logger.warning(
                    "label_hydration_failed_open exception_type=%s",
                    type(exc).__name__,
                )
                metadata["labelHydrationFallback"] = True
            api_failed = True

    fresh = {}
    for task in pending:
        key = (task["qid"], task.get("taskType"))
        if api_failed:
            is_open = True
        else:
            entity = entities.get(task["qid"])
            is_open = True if entity is None else gap_is_open(task, entity, chain[0])
            if entity is not None:
                checked.add(key)
                revision = entity_revision(entity)
                if revision is not None:
                    metadata.setdefault("entityBaselines", {})[
                        f"{key[0]}:{key[1]}"
                    ] = {
                        "revision": revision,
                        "state": relevant_state(key[1], entity, chain[0]),
                    }
        fresh[key] = is_open
        if memoized and not api_failed:
            _memo[
                (task["qid"], task.get("taskType"),
                 gap_language(task.get("taskType"), chain[0]))
            ] = (now, is_open)

    _hydrate_labels(
        needs_labels, entities, chain, chain[0], now,
        memoize=memoized and not api_failed,
    )

    results = {**cached, **fresh}
    for task in tasks:
        key = (task["qid"], task.get("taskType"))
        if key in checked or gap_language(key[1], chain[0]) is None:
            task["gapLanguage"] = gap_language(key[1], chain[0])
    open_tasks = [
        task for task in tasks
        if results.get((task["qid"], task.get("taskType")), True)
    ]
    resolved = [
        key for key, is_open in results.items()
        if not is_open
        and _resolves_pool_row(gap_language(key[1], chain[0]))
    ]

    if return_metadata:
        return open_tasks, resolved, metadata
    return open_tasks, resolved


def localize_labels(tasks, language=None, return_metadata=False):
    """Hydrate labels in ``language`` without re-validating the gaps.

    Used where tasks come straight from the pool (e.g. campaigns). Results are
    memoized per item and language; API failures keep the stored labels. When
    ``return_metadata`` is true, a safe metadata dict reports label fallback.
    """
    metadata = {"labelHydrationFallback": False}
    if not tasks:
        if return_metadata:
            return tasks, metadata
        return tasks

    chain = label_language_chain(language or DEFAULT_LABEL_LANGUAGE)
    now = time.time()
    needs_labels = [
        task for task in tasks if not _apply_memoized_label(task, chain[0], now)
    ]
    if not needs_labels:
        if return_metadata:
            return tasks, metadata
        return tasks

    try:
        entities = get_entities(
            [task["qid"] for task in needs_labels],
            props="labels",
            languages="|".join(chain),
        )
        api_failed = False
    except Exception as exc:
        logger.warning(
            "label_hydration_failed_open exception_type=%s",
            type(exc).__name__,
        )
        entities, api_failed = {}, True
        metadata["labelHydrationFallback"] = True

    _hydrate_labels(needs_labels, entities, chain, chain[0], now, memoize=not api_failed)

    if return_metadata:
        return tasks, metadata
    return tasks


def clear_memo():
    _memo.clear()
    _label_memo.clear()
