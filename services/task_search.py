import logging
from collections.abc import Mapping, Sequence
from typing import Any

from services import validation_service
from services.sparql_builder import build_query
from services.task_types import build_tasks
from utils import fetcher

logger = logging.getLogger(__name__)


def run_query(query):
    """Call the configured WDQS fetcher so callers can mock one seam."""
    return fetcher.run_query(query)


def filter_open_tasks(tasks, memoized=False, language=None):
    """Validate generated tasks through the shared validation service."""
    if language is None:
        return validation_service.filter_open_tasks(
            tasks, memoized=memoized
        )
    return validation_service.filter_open_tasks(
        tasks, memoized=memoized, language=language
    )


def search_tasks(
    resolved_country: Mapping[str, str],
    topic: str,
    task_type: str,
    limit: int,
    language: str | None = None,
) -> list[dict[str, Any]]:
    """Run the shared bounded Wikidata task search and validate its results."""
    query = build_query(
        resolved_country["qid"],
        topic,
        task_type,
        limit=limit,
        language=language,
    )
    raw_tasks = run_query(query)
    tasks = build_tasks(
        raw_tasks,
        resolved_country,
        topic,
        task_type,
        language=language,
    )
    if language is None:
        tasks, _ = filter_open_tasks(tasks, memoized=True)
    else:
        tasks, _ = filter_open_tasks(
            tasks, memoized=True, language=language
        )
    return tasks


def search_tasks_multi(
    resolved_country: Mapping[str, str],
    topic: str,
    task_types: Sequence[str],
    limit: int,
    language: str | None = None,
) -> list[dict[str, Any]]:
    """Search several task types, merge results, and keep a bounded batch."""
    results: list[dict[str, Any]] = []
    seen: set[tuple[Any, Any]] = set()
    errors: list[Exception] = []

    for task_type in dict.fromkeys(task_types):
        try:
            tasks = search_tasks(
                resolved_country,
                topic,
                task_type,
                limit,
                language=language,
            )
        except (fetcher.FetchError, ValueError) as exc:
            logger.warning(
                "Direct Wikidata query failed for %s: %s", task_type, exc
            )
            errors.append(exc)
            continue

        for task in tasks:
            key = (task.get("qid"), task.get("taskType"))
            if key not in seen:
                seen.add(key)
                results.append(task)

    if not results and errors:
        raise errors[-1]

    results.sort(key=lambda task: str(task.get("label") or "").casefold())
    return results[:limit]
