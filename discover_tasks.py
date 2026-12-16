"""Continuously discover new Wikidata gaps into a persistent task pool.

Run on a schedule. Each concrete filter combination keeps its own WDQS OFFSET
cursor; a successful batch advances it, an empty batch resets it to zero so
already-fixed gaps drop out naturally and new ones surface over time.

Interactive requests never call this job's SPARQL path — they read the pooled
tasks from SQLite. The "Refresh from Wikidata" button queues a combo here.
"""

import argparse
import json
import logging
import os
import time
from contextvars import ContextVar
from datetime import datetime, timezone

from database.db import ensure_schema
from services.cache_service import (
    FOLLOWUP_REQUEST_PRIORITY,
    check_task_pool_integrity,
    count_orphaned_tasks,
    delete_orphaned_tasks,
    count_refresh_requests,
    ensure_combo_state,
    filter_unseen,
    get_combo_state,
    get_discovery_metrics,
    get_due_combo_keys,
    get_sampling_offset,
    get_task_ids,
    link_combo_tasks,
    make_search_key,
    mark_resolved,
    pop_refresh_request_items,
    record_discovery_metrics,
    record_seen,
    retry_refresh,
    save_tasks,
    set_combo_cursor,
    set_sampling_offset,
)
from services.campaigns import get_campaigns
from services.country_service import refresh_countries, resolve_country
from services.property_catalog import (
    POOL_LANGUAGE,
    TOPICS,
    property_applies_to_topic,
    property_task_types,
)
from services.sparql_builder import QUERY_LIMIT, build_query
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
WORKER_POLL_SECONDS = 30
WORKER_MAX_QUERIES_PER_CYCLE = 2
WORKER_SWEEP_QUERIES = 10
RETRY_DELAY_SECONDS = 300
DEFER_DELAY_SECONDS = 5

# Broad-request sampling controls. The worldwide sample bounds concrete combos
# selected for an all-countries request; the budget bounds any broad request.
WORLDWIDE_SAMPLE_SIZE = 10
CONCRETE_COMBO_BUDGET = 20
WORLDWIDE_SAMPLE_SIZE_ENV = "SCOUT_WORLDWIDE_SAMPLE_SIZE"
CONCRETE_COMBO_BUDGET_ENV = "SCOUT_CONCRETE_COMBO_BUDGET"

_SAMPLING_CONTROLS = ContextVar("discovery_sampling_controls", default=None)


def _positive_int_setting(value, label):
    if isinstance(value, bool):
        raise ValueError(f"{label} must be a positive integer.")
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must be a positive integer.") from exc
    if number < 1:
        raise ValueError(f"{label} must be a positive integer.")
    return number


def get_worldwide_sample_size(explicit=None):
    if explicit is not None:
        return _positive_int_setting(explicit, "Worldwide sample size")
    raw = os.environ.get(WORLDWIDE_SAMPLE_SIZE_ENV)
    if raw is not None and str(raw).strip():
        return _positive_int_setting(raw.strip(), "Worldwide sample size")
    return _positive_int_setting(WORLDWIDE_SAMPLE_SIZE, "Worldwide sample size")


def get_concrete_combo_budget(explicit=None):
    if explicit is not None:
        return _positive_int_setting(explicit, "Concrete combo budget")
    raw = os.environ.get(CONCRETE_COMBO_BUDGET_ENV)
    if raw is not None and str(raw).strip():
        return _positive_int_setting(raw.strip(), "Concrete combo budget")
    return _positive_int_setting(CONCRETE_COMBO_BUDGET, "Concrete combo budget")


def _sampling_controls(args):
    return {
        "worldwide_sample_size": get_worldwide_sample_size(
            getattr(args, "worldwide_sample_size", None)
        ),
        "concrete_combo_budget": get_concrete_combo_budget(
            getattr(args, "concrete_combo_budget", None)
        ),
    }


def _now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


_CYCLE_METRICS = ContextVar("discovery_cycle_metrics", default=None)


def _new_cycle_stats():
    return {"query_duration_ms": 0.0, "tasks_saved": 0}


def _record_query_duration(started_at):
    stats = _CYCLE_METRICS.get()
    if stats is not None:
        stats["query_duration_ms"] += (time.perf_counter() - started_at) * 1000


def _record_tasks_saved(count):
    stats = _CYCLE_METRICS.get()
    if stats is not None:
        stats["tasks_saved"] += count


def _record_cycle_metrics(
    *,
    mode,
    started_at,
    started,
    queued_requests,
    stats,
    attempted,
    successes,
    routine_attempted=0,
    routine_successes=0,
):
    query_count = attempted + routine_attempted
    success_count = successes + routine_successes
    metrics = {
        "mode": mode,
        "started_at": started_at,
        "finished_at": _now_iso(),
        "duration_ms": round((time.perf_counter() - started) * 1000, 3),
        "query_count": query_count,
        "query_duration_ms": round(stats["query_duration_ms"], 3),
        "successes": success_count,
        "failures": max(0, query_count - success_count),
        "queued_requests": queued_requests,
        "queued_requests_remaining": count_refresh_requests(),
        "tasks_saved": stats["tasks_saved"],
    }
    recorded = record_discovery_metrics(metrics)
    logger.info(
        "discovery_cycle_metrics %s",
        json.dumps(recorded, sort_keys=True),
    )
    return recorded


def next_cursor(current, batch_size):
    """Advance by a full batch; restart from zero once the gaps are exhausted.

    Resetting on a short batch means the next cycle scans from the start again
    and picks up newly opened gaps without paying an ever-growing OFFSET.
    """
    return current + batch_size if batch_size >= QUERY_LIMIT else 0


def concrete_pairs(topic, task_type):
    """Expand broad filters into concrete queries with implemented rules."""
    topics = list(TOPICS) if topic == "all" else [topic]
    types = property_task_types() if task_type == "any" else [task_type]

    pairs = []
    for candidate_topic in topics:
        if candidate_topic not in TOPICS:
            continue
        for candidate_type in types:
            if property_applies_to_topic(candidate_type, candidate_topic):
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


def expand_request_key(
    combo_key,
    *,
    concrete_combo_budget=None,
    worldwide_sample_size=None,
):
    """Turn a requested filter key into a fair, bounded concrete-combo slice.

    All concrete combos keep their existing ``combo_state`` rows (including
    cursors). Broad expansions are capped by the concrete-combo budget, and
    worldwide requests are additionally capped by the worldwide sample size.
    Selection rotates fairly from a persisted offset so repeated broad requests
    eventually cover every concrete combo without resetting per-combo state.
    """
    parts = str(combo_key).split("|")
    if len(parts) < 3:
        return []

    country, topic, task_type = parts[0], parts[1], parts[2]
    resolved = resolve_country(country)
    if not resolved:
        logger.warning("Queued combo has unknown country: %s", country)
        return []

    candidates = []
    for concrete_topic, concrete_type in concrete_pairs(topic, task_type):
        key = make_search_key(resolved["name"], concrete_topic, concrete_type)
        ensure_combo_state(key, country, concrete_topic, concrete_type)
        candidates.append(key)

    if not candidates:
        return []

    controls = _SAMPLING_CONTROLS.get() or {}
    if concrete_combo_budget is None:
        concrete_combo_budget = controls.get("concrete_combo_budget")
    if worldwide_sample_size is None:
        worldwide_sample_size = controls.get("worldwide_sample_size")
    budget = get_concrete_combo_budget(concrete_combo_budget)
    sample_size = get_worldwide_sample_size(worldwide_sample_size)

    limit = min(len(candidates), budget)
    if resolved["qid"] == "ALL":
        limit = min(limit, sample_size)
    if limit >= len(candidates):
        return candidates

    scope_key = make_search_key(resolved["name"], topic, task_type)
    offset = get_sampling_offset(scope_key)
    start = offset % len(candidates)
    selected = [
        candidates[(start + index) % len(candidates)]
        for index in range(limit)
    ]
    set_sampling_offset(scope_key, (start + limit) % len(candidates))
    return selected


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
            limit=QUERY_LIMIT, offset=state["cursor"], language=POOL_LANGUAGE,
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

    tasks = build_tasks(
        data, resolved, state["topic"], state["task_type"], language=POOL_LANGUAGE
    )

    # The pool is shared by every visitor, so it always stores the English
    # label (or "mul"); other languages are hydrated per request.
    open_tasks, resolved_keys = filter_open_tasks(
        tasks, language=POOL_LANGUAGE
    )
    if resolved_keys:
        mark_resolved(resolved_keys)

    new_tasks = filter_unseen(combo_key, open_tasks)
    if new_tasks:
        saved = save_tasks(new_tasks)
        saved_count = saved if isinstance(saved, int) else len(new_tasks)
        _record_tasks_saved(saved_count)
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


def _refresh_country_cache():
    """Country data is refreshed here, never on a user request."""
    try:
        refresh_countries()
    except Exception as e:
        logger.warning("Country refresh failed — keeping cached list. %s", e)


def _drain_queue(refreshed, max_requests, max_queries, sleep_seconds):
    """Serve queued filter requests first, a few WDQS queries at a time."""
    ok = 0
    attempted = 0

    for request in pop_refresh_request_items(limit=max_requests):
        requested = request["combo_key"]
        keys = expand_request_key(requested)
        # A concrete user selection keeps its priority when it has to wait for
        # the next cycle. Leftovers from a broad expansion stay below new
        # selections but above the routine backlog.
        child_priority = (
            request["priority"]
            if keys == [requested]
            else FOLLOWUP_REQUEST_PRIORITY
        )

        for key in keys:
            if max_queries is not None and attempted >= max_queries:
                # A broad filter expands into many concrete combos. Leave the
                # rest queued so the next cycle picks them up without a burst.
                retry_refresh(key, DEFER_DELAY_SECONDS, child_priority)
                continue
            if key in refreshed:
                continue
            refreshed.add(key)
            attempted += 1
            started = time.perf_counter()
            try:
                success = refresh_combo(key)
            finally:
                _record_query_duration(started)
            if success:
                ok += 1
            else:
                # WDQS failures are retried later, not in a tight loop.
                retry_refresh(key, RETRY_DELAY_SECONDS, child_priority)
            time.sleep(sleep_seconds)

    return ok, attempted


def _sweep_due(refreshed, interval, max_queries, sleep_seconds):
    """Refresh combos that have not been checked recently."""
    ok = 0
    attempted = 0

    for key in get_due_combo_keys(interval):
        if key in refreshed:
            continue
        if max_queries is not None and attempted >= max_queries:
            break
        refreshed.add(key)
        attempted += 1
        started = time.perf_counter()
        try:
            success = refresh_combo(key)
        finally:
            _record_query_duration(started)
        if success:
            ok += 1
        time.sleep(sleep_seconds)

    return ok, attempted


def run_worker_cycle(args, last_routine):
    """Run and record one structured worker cycle.

    Returns ``(metrics, updated_last_routine)``. The caller remains responsible
    for any idle poll sleep after an empty cycle.
    """
    started_at = _now_iso()
    started = time.perf_counter()
    queued_requests = count_refresh_requests()
    stats = _new_cycle_stats()
    sampling_token = _SAMPLING_CONTROLS.set(_sampling_controls(args))
    metrics_token = _CYCLE_METRICS.set(stats)
    try:
        refreshed = set()
        ok, attempted = _drain_queue(
            refreshed, args.max_requests,
            args.worker_max_queries, args.sleep,
        )

        routine_ok = routine_attempted = 0
        if not attempted and time.time() - last_routine >= args.interval:
            routine_ok, routine_attempted = _sweep_due(
                refreshed, args.interval,
                args.worker_sweep_queries, args.sleep,
            )
            last_routine = time.time()
            logger.info(
                "Routine sweep: %s/%s batches refreshed",
                routine_ok, routine_attempted,
            )
    finally:
        _CYCLE_METRICS.reset(metrics_token)
        _SAMPLING_CONTROLS.reset(sampling_token)

    metrics = _record_cycle_metrics(
        mode="worker",
        started_at=started_at,
        started=started,
        queued_requests=queued_requests,
        stats=stats,
        attempted=attempted,
        successes=ok,
        routine_attempted=routine_attempted,
        routine_successes=routine_ok,
    )
    return metrics, last_routine


def run_single_cycle(args):
    """Run one non-worker CLI pass and record the same structured metrics."""
    started_at = _now_iso()
    started = time.perf_counter()
    queued_requests = count_refresh_requests()
    stats = _new_cycle_stats()
    sampling_token = _SAMPLING_CONTROLS.set(_sampling_controls(args))
    metrics_token = _CYCLE_METRICS.set(stats)
    try:
        refreshed = set()
        ok, attempted = _drain_queue(
            refreshed, args.max_requests, None, args.sleep,
        )
        sweep_ok, sweep_attempted = _sweep_due(
            refreshed, args.interval, None, args.sleep,
        )
    finally:
        _CYCLE_METRICS.reset(metrics_token)
        _SAMPLING_CONTROLS.reset(sampling_token)

    metrics = _record_cycle_metrics(
        mode="single_run",
        started_at=started_at,
        started=started,
        queued_requests=queued_requests,
        stats=stats,
        attempted=attempted,
        successes=ok,
        routine_attempted=sweep_attempted,
        routine_successes=sweep_ok,
    )
    return metrics, ok, attempted, sweep_ok, sweep_attempted


def run_worker(args):
    """Keep draining filter requests with a small, rate-friendly WDQS load."""
    logger.info(
        "Worker started: poll=%ss, queued queries per cycle=%s",
        args.poll, args.worker_max_queries,
    )
    # The first sweep is an hour away; on startup all capacity goes to filter
    # selections that users are actually waiting for.
    last_routine = time.time()

    while True:
        metrics, last_routine = run_worker_cycle(args, last_routine)
        if metrics["query_count"] == 0:
            time.sleep(args.poll)


def main():
    parser = argparse.ArgumentParser(description="Discover new Scout tasks")
    parser.add_argument("--sleep", type=int, default=SLEEP_SECONDS,
                        help="Seconds between WDQS queries")
    parser.add_argument("--interval", type=int,
                        default=REFRESH_INTERVAL_SECONDS,
                        help="How often a combo should be refreshed (seconds)")
    parser.add_argument("--max-requests", type=int, default=MAX_REQUESTS_PER_RUN,
                        help="Queued refresh requests handled per run")
    parser.add_argument("--worker", action="store_true",
                        help="Run continuously and drain refresh requests")
    parser.add_argument("--poll", type=int, default=WORKER_POLL_SECONDS,
                        help="Seconds between empty worker polls")
    parser.add_argument("--worker-max-queries", type=int,
                        default=WORKER_MAX_QUERIES_PER_CYCLE,
                        help="WDQS queries per worker cycle")
    parser.add_argument("--worker-sweep-queries", type=int,
                        default=WORKER_SWEEP_QUERIES,
                        help="Routine sweeps per worker hour")
    parser.add_argument(
        "--cleanup-orphaned",
        action="store_true",
        help="Clean up orphaned task rows and exit",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Apply orphaned task cleanup (requires --cleanup-orphaned)",
    )
    parser.add_argument(
        "--worldwide-sample-size",
        type=int,
        default=None,
        help=(
            "Concrete combos sampled per broad worldwide request "
            f"(default {WORLDWIDE_SAMPLE_SIZE}; env "
            f"{WORLDWIDE_SAMPLE_SIZE_ENV})"
        ),
    )
    parser.add_argument(
        "--concrete-combo-budget",
        type=int,
        default=None,
        help=(
            "Maximum concrete combos expanded per broad request "
            f"(default {CONCRETE_COMBO_BUDGET}; env "
            f"{CONCRETE_COMBO_BUDGET_ENV})"
        ),
    )
    parser.add_argument("--show-metrics", action="store_true",
                        help="Print recent discovery cycle metrics as JSON and exit")
    parser.add_argument(
        "--check-integrity",
        "--integrity-check",
        dest="check_integrity",
        action="store_true",
        help=(
            "Run read-only SQLite integrity and foreign-key checks for the "
            "task pool, print a JSON report, and exit"
        ),
    )
    parser.add_argument("--metrics-limit", type=int, default=50,
                        help="Number of recent metrics rows to show")
    args = parser.parse_args()

    if args.check_integrity:
        report = check_task_pool_integrity()
        print(json.dumps(report, indent=2, sort_keys=True))
        if not report["ok"]:
            raise SystemExit(1)
        return

    if args.apply and not args.cleanup_orphaned:
        parser.error("--apply requires --cleanup-orphaned")

    if args.cleanup_orphaned:
        ensure_schema()
        if args.apply:
            deleted = delete_orphaned_tasks()
            print(f"Cleanup applied. Deleted {deleted} orphaned task rows.")
        else:
            count = count_orphaned_tasks()
            print(
                f"Dry run: {count} orphaned task rows would be deleted. "
                "No records were changed."
            )
        print(
            "Backup note: Back up the SQLite database before applying. "
            "Restore that backup if you need to roll back."
        )
        return

    if args.show_metrics:
        print(json.dumps(
            get_discovery_metrics(args.metrics_limit),
            indent=2,
            sort_keys=True,
        ))
        return

    ensure_schema()
    _refresh_country_cache()
    seed_combos()

    if args.worker:
        run_worker(args)
        return

    _, ok, attempted, sweep_ok, sweep_attempted = run_single_cycle(args)

    print(
        f"Done. {ok + sweep_ok}/{attempted + sweep_attempted} "
        f"discovery batches refreshed."
    )


if __name__ == "__main__":
    main()
