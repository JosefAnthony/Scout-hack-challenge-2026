"""Repeatable SPARQL query-generation benchmarks.

The cases live in ``tests/fixtures/query_benchmarks.json`` and never contact
Wikidata, so the results only reflect local query construction time and size.
Run from the repository root::

    python tests/benchmark_sparql_queries.py
"""

import argparse
import json
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# Keep the benchmark from writing the repository's tracked database. The
# bundled country seed list resolves the fixture cases without network access.
os.environ.setdefault(
    "SCOUT_DB_PATH", str(Path(tempfile.mkdtemp()) / "benchmark_tasks.db")
)

from services.sparql_builder import build_query

FIXTURE_FILE = ROOT / "tests" / "fixtures" / "query_benchmarks.json"


def load_benchmarks():
    """Return the benchmark cases from the fixture file."""
    with FIXTURE_FILE.open(encoding="utf-8") as fixture:
        data = json.load(fixture)

    return data["benchmarks"]


def benchmark_case(case, iterations, warmup):
    """Measure query generation for one fixture case."""
    query_args = {
        "country": case["country"],
        "topic": case["topic"],
        "task_type": case["task_type"],
        "limit": 20,
        "offset": 0,
    }

    for _ in range(warmup):
        build_query(**query_args)

    durations = []
    query = ""

    for _ in range(iterations):
        start = time.perf_counter_ns()
        query = build_query(**query_args)
        durations.append((time.perf_counter_ns() - start) / 1_000_000)

    return {
        "name": case["name"],
        "median_ms": statistics.median(durations),
        "minimum_ms": min(durations),
        "maximum_ms": max(durations),
        "query_chars": len(query),
        "query_bytes": len(query.encode("utf-8")),
    }


def main():
    parser = argparse.ArgumentParser(
        description="Benchmark local SPARQL query generation."
    )
    parser.add_argument("--iterations", type=int, default=100)
    parser.add_argument("--warmup", type=int, default=10)
    args = parser.parse_args()

    if args.iterations < 1 or args.warmup < 0:
        parser.error("Iterations must be positive and warmup cannot be negative.")

    for case in load_benchmarks():
        result = benchmark_case(case, args.iterations, args.warmup)
        print(
            f"{result['name']}: "
            f"median={result['median_ms']:.3f} ms, "
            f"min={result['minimum_ms']:.3f} ms, "
            f"max={result['maximum_ms']:.3f} ms, "
            f"size={result['query_chars']} characters/"
            f"{result['query_bytes']} bytes"
        )


if __name__ == "__main__":
    main()
