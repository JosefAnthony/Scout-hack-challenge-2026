import argparse
import logging
import time

from database.db import ensure_schema
from services.country_service import (
    get_african_countries,
    refresh_countries,
    resolve_country,
)
from services.sparql_builder import TOPICS, build_query
from services.task_types import build_tasks
from services.cache_service import get_cached_combos, replace_combo_tasks
from utils.fetcher import FetchError, run_query

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s"
)
logger = logging.getLogger("refresh")

SLEEP_SECONDS = 2

TASK_TYPES_BY_TOPIC = {
    "musicians": ["missing_birthdate", "missing_genre", "missing_description", "missing_reference"],
    "writers": ["missing_birthdate", "missing_description", "missing_reference"],
    "politicians": ["missing_birthdate", "missing_description", "missing_reference"],
    "actors": ["missing_birthdate", "missing_description", "missing_reference"],
    "scientists": ["missing_birthdate", "missing_description", "missing_reference"],
    "women_scientists": ["missing_birthdate", "missing_description", "missing_reference"],
}


def refresh_combo(country_name, topic, task_type):

    resolved = resolve_country(country_name)

    if not resolved:
        logger.warning("Skipping unresolvable country: %s", country_name)
        return False

    try:
        query = build_query(resolved["qid"], topic, task_type)
    except ValueError as e:
        logger.warning("Skipping (%s | %s | %s): %s", country_name, topic, task_type, e)
        return False

    try:
        data = run_query(query)
    except FetchError as e:
        logger.error("WDQS failed for %s | %s | %s — keeping old cache. %s",
                     country_name, topic, task_type, e)
        return False

    tasks = build_tasks(data, resolved, topic, task_type)

    replace_combo_tasks(tasks, resolved["name"], topic, task_type)

    logger.info("Refreshed %s | %s | %s: %s tasks",
                resolved["name"], topic, task_type, len(tasks))
    return True


def collect_combos(args):

    combos = set()

    if args.all:

        for country in get_african_countries():
            for topic in args_topics(args):
                for task_type in TASK_TYPES_BY_TOPIC.get(topic, []):
                    combos.add((country["name"], topic, task_type))

    elif args.countries:

        for value in args.countries.split(","):
            resolved = resolve_country(value.strip())
            if not resolved:
                logger.warning("Unknown country: %s", value.strip())
                continue
            for topic in args_topics(args):
                for task_type in TASK_TYPES_BY_TOPIC.get(topic, []):
                    combos.add((resolved["name"], topic, task_type))

    else:

        for country, topic, task_type in get_cached_combos():
            if topic not in TASK_TYPES_BY_TOPIC:
                continue
            if args.topics and topic not in args.topics:
                continue
            combos.add((country, topic, task_type))

    return sorted(combos)


def args_topics(args):
    topics = args.topics.split(",") if args.topics else list(TASK_TYPES_BY_TOPIC)
    return [t for t in topics if t in TOPICS]


def main():

    parser = argparse.ArgumentParser(description="Refresh Scout's task and country caches")
    parser.add_argument("--countries", help="Comma-separated country names/QIDs to refresh")
    parser.add_argument("--topics", help="Comma-separated topics to refresh")
    parser.add_argument("--all", action="store_true",
                        help="Sweep every African country and topic (slow: ~1000 queries)")
    parser.add_argument("--skip-countries", action="store_true",
                        help="Skip the country list refresh")
    args = parser.parse_args()

    ensure_schema()

    print("Refreshing task cache...")

    # ================= COUNTRIES FIRST =================
    if not args.skip_countries:
        try:
            countries = refresh_countries()
            print(f"Country cache refreshed: {len(countries)} countries")
        except FetchError as e:
            print(f"Country refresh failed — keeping previous cache. {e}")

    # ================= TASK COMBOS =================
    combos = collect_combos(args)

    if not combos:
        print("Nothing to refresh. Use --countries or --all for a wider sweep.")
        return

    print(f"{len(combos)} combos to refresh")

    ok = 0
    for country, topic, task_type in combos:
        print(f"Refreshing: {country} | {topic} | {task_type}")
        if refresh_combo(country, topic, task_type):
            ok += 1
        time.sleep(SLEEP_SECONDS)

    print(f"Done. {ok}/{len(combos)} combos refreshed "
          f"({len(combos) - ok} kept their previous cache).")


if __name__ == "__main__":
    main()
