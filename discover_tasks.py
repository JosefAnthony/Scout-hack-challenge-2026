"""Continuously discover new Wikidata gaps into a persistent task pool.

Run on a schedule. Each concrete filter combination keeps its own WDQS OFFSET
cursor; a successful batch advances it, an empty batch resets it to zero so
already-fixed gaps drop out naturally and new ones surface over time.

Interactive requests never call this job's SPARQL path — they read the pooled
tasks from SQLite. The "Refresh from Wikidata" button queues a combo here.
"""

import argparse
import logging
import time
from datetime import datetime, timezone

from database.db import ensure_schema
from services.cache_service import (
    ensure_combo_state,
    filter_unseen,
    get_combo_state,
    get_due_combo_keys,
    get_task_ids,
    link_combo_tasks,
    make_search_key,
    mark_resolved,
    pop_refresh_requests,
    record_seen,
    save_tasks,
    set_combo_cursor,
)
from services.campaigns import get_campaigns
from services.country_service import refresh_countries, resolve_country
from services.sparql_builder import QUERY_LIMIT, TASK_TYPE_FILTERS, TOPICS, build_query
from services.task_types import build_tasks
from services.validation_service import filter_open_tasks
from utils.fetcher import FetchError, run_query

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s"
)
logger = logging.getLogger("discover")

SLEEP_SECONDS = 5
REFRESH_INTERVAL_SECONDS = 60 * 60
MAX_REQUESTS_PER_RUN = 10


def _now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def next_cursor(current, batch_size):
    """Advance by a full batch; restart from zero once the gaps are exhausted.

    Resetting on a short batch means the next cycle scans from the start again
    and picks up newly opened gaps without paying an ever-growing OFFSET.
    """
    return current + batch_size if batch_size >= QUERY_LIMIT else 0


def concrete_pairs(topic, task_type):
    """Expand broad filters into the concrete queries the job actually runs."""
    topics = list(TOPICS) if topic == "all" else [topic]
    types = list(TASK_TYPE_FILTERS) if task_type == "any" else [task_type]

    pairs = []
    for candidate_topic in topics:
        if candidate_topic not in TOPICS:
            continue
        for candidate_type in types:
            if candidate_type not in TASK_TYPE_FILTERS:
                continue
            if candidate_type == "missing_genre" and candidate_topic != "musicians":
                continue
            pairs.append((candidate_topic, candidate_type))
    return pairs


def combo_aliases(country_name, topic, task_type):
    """Every filter key that should surface a task found by a concrete query."""
    return [
        make_search_key(country_name, alias_topic, alias_type)
        for alias_topic in (topic, "all")
        for alias_type in (task_type, "any")
    ]


def default_combos():
    combos = [("all", "all", "any"), ("africa", "all", "any")]
    combos.extend(("africa", topic, "any") for topic in TOPICS)
    for campaign in get_campaigns():
        for task_type in campaign["task_types"]:
            combos.append((campaign["country"], campaign["topic"], task_type))
    return combos


def expand_request_key(combo_key):
    """Turn a requested filter key into concrete, cursor-tracked combos."""
    parts = str(combo_key).split("|")
    if len(parts) < 3:
        return []

    country, topic, task_type = parts[0], parts[1], parts[2]
    resolved = resolve_country(country)
    if not resolved:
        logger.warning("Queued combo has unknown country: %s", country)
        return []

    keys = []
    for concrete_topic, concrete_type in concrete_pairs(topic, task_type):
        key = make_search_key(resolved["name"], concrete_topic, concrete_type)
        ensure_combo_state(key, country, concrete_topic, concrete_type)
        keys.append(key)
    return keys


def seed_combos():
    seeded = set()
    for country, topic, task_type in default_combos():
        resolved = resolve_country(country)
        if not resolved:
            continue
        for concrete_topic, concrete_type in concrete_pairs(topic, task_type):
            key = make_search_key(resolved["name"], concrete_topic, concrete_type)
            ensure_combo_state(key, country, concrete_topic, concrete_type)
            seeded.add(key)
    return seeded


def refresh_combo(combo_key):
    """Query one WDQS batch, validate it, and append new tasks to the pool."""
    state = get_combo_state(combo_key)
    if not state:
        return False

    resolved = resolve_country(state["country"])
    if not resolved:
        logger.warning("Skipping unresolvable country for %s", combo_key)
        set_combo_cursor(combo_key, 0, success=False)
        return False

    try:
        query = build_query(
            resolved["qid"], state["topic"], state["task_type"],
            limit=QUERY_LIMIT, offset=state["cursor"],
        )
    except ValueError as e:
        logger.warning("Skipping %s: %s", combo_key, e)
        set_combo_cursor(combo_key, state["cursor"], success=False)
        return False

    try:
        data = run_query(query)
    except FetchError as e:
        logger.error("WDQS failed for %s — keeping pool. %s", combo_key, e)
        set_combo_cursor(combo_key, state["cursor"], success=False)
        return False

    tasks = build_tasks(data, resolved, state["topic"], state["task_type"])

    open_tasks, resolved_keys = filter_open_tasks(tasks)
    if resolved_keys:
        mark_resolved(resolved_keys)

    new_tasks = filter_unseen(combo_key, open_tasks)
    if new_tasks:
        save_tasks(new_tasks)
        task_ids = get_task_ids(new_tasks)
        discovered_at = _now_iso()
        for alias in combo_aliases(
            resolved["name"], state["topic"], state["task_type"]
        ):
            link_combo_tasks(alias, task_ids, discovered_at)

    # Record every returned QID, including ones already seen or now resolved,
    # so the next batch moves forward instead of returning the same head again.
    record_seen(combo_key, [task["qid"] for task in tasks])

    cursor = next_cursor(state["cursor"], len(data or []))
    set_combo_cursor(combo_key, cursor, success=True)

    logger.info(
        "Discovered %s | %s | %s: %s returned, %s new, cursor %s",
        state["country"], state["topic"], state["task_type"],
        len(data or []), len(new_tasks), cursor,
    )
    return True


def main():
    parser = argparse.ArgumentParser(description="Discover new Scout tasks")
    parser.add_argument("--sleep", type=int, default=SLEEP_SECONDS,
                        help="Seconds between WDQS queries")
    parser.add_argument("--interval", type=int,
                        default=REFRESH_INTERVAL_SECONDS,
                        help="How often a combo should be refreshed (seconds)")
    parser.add_argument("--max-requests", type=int, default=MAX_REQUESTS_PER_RUN,
                        help="Queued refresh requests handled per run")
    args = parser.parse_args()

    ensure_schema()

    # Country data is refreshed here, never on a user request. A failure keeps
    # the previous cache (or the bundled seed) and discovery still proceeds.
    try:
        refresh_countries()
    except Exception as e:
        logger.warning("Country refresh failed — keeping cached list. %s", e)

    seed_combos()

    refreshed = set()
    ok = 0
    attempted = 0

    # Button clicks take priority over the routine sweep.
    for requested in pop_refresh_requests(limit=args.max_requests):
        for key in expand_request_key(requested):
            if key in refreshed:
                continue
            refreshed.add(key)
            attempted += 1
            if refresh_combo(key):
                ok += 1
            time.sleep(args.sleep)

    for key in get_due_combo_keys(args.interval):
        if key in refreshed:
            continue
        refreshed.add(key)
        attempted += 1
        if refresh_combo(key):
            ok += 1
        time.sleep(args.sleep)

    print(f"Done. {ok}/{attempted} discovery batches refreshed.")


if __name__ == "__main__":
    main()
