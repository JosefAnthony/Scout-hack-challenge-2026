"""Warm the full-result search cache so finder requests never wait on WDQS.

Run this on a schedule (every 6 hours is plenty for Wikidata gap data). Each
popular filter combination is queried once and stored in the same SQLite
database the webservice reads, so interactive requests are answered in
milliseconds. The webservice can still force a fresh query with ``live=1``.
"""

import argparse
import logging
import time

from database.db import ensure_schema
from services.cache_service import make_search_key, save_search
from services.country_service import resolve_country
from services.sparql_builder import QUERY_LIMIT, TOPICS, build_query
from services.task_types import build_tasks
from utils.fetcher import FetchError, run_query

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s"
)
logger = logging.getLogger("refresh-searches")

SLEEP_SECONDS = 5

DEFAULT_COMBOS = [
    ("all", "all", "any"),
    ("africa", "all", "any"),
    ("all", "all", "missing_birthdate"),
    ("africa", "all", "missing_birthdate"),
    ("africa", "all", "missing_description"),
] + [("africa", topic, "any") for topic in TOPICS]


def warm_search(country, topic, task_type):

    resolved = resolve_country(country)
    if not resolved:
        logger.warning("Skipping unresolvable country: %s", country)
        return False

    try:
        query = build_query(resolved["qid"], topic, task_type, limit=QUERY_LIMIT)
    except ValueError as e:
        logger.warning("Skipping (%s | %s | %s): %s", country, topic, task_type, e)
        return False

    try:
        data = run_query(query)
    except FetchError as e:
        logger.error(
            "WDQS failed for %s | %s | %s — keeping previous cache. %s",
            country, topic, task_type, e
        )
        return False

    tasks = build_tasks(data, resolved, topic, task_type)
    broad_filter = (
        resolved["qid"] == "ALL" or topic == "all" or task_type == "any"
    )
    payload = {
        "tasks": tasks,
        "total": len(tasks),
        "capped": bool(broad_filter and len(tasks) >= QUERY_LIMIT),
        "sampled": bool(broad_filter),
    }

    search_key = make_search_key(resolved["name"], topic, task_type)
    save_search(search_key, payload)

    logger.info(
        "Warmed %s | %s | %s: %s tasks", country, topic, task_type, len(tasks)
    )
    return True


def main():

    parser = argparse.ArgumentParser(description="Warm Scout's search cache")
    parser.add_argument("--sleep", type=int, default=SLEEP_SECONDS,
                        help="Seconds to wait between WDQS queries")
    args = parser.parse_args()

    ensure_schema()
    print(f"Warming {len(DEFAULT_COMBOS)} searches...")

    ok = 0
    for country, topic, task_type in DEFAULT_COMBOS:
        print(f"Warming: {country} | {topic} | {task_type}")
        if warm_search(country, topic, task_type):
            ok += 1
        time.sleep(args.sleep)

    print(f"Done. {ok}/{len(DEFAULT_COMBOS)} searches refreshed.")


if __name__ == "__main__":
    main()
