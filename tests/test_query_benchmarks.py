import json
import sys
from pathlib import Path

from benchmark_sparql_queries import (
    FIXTURE_FILE,
    benchmark_case,
    load_benchmarks,
    main,
)

ROOT = Path(__file__).resolve().parents[1]


def test_fixture_file_is_where_the_runner_expects_it():
    assert FIXTURE_FILE == ROOT / "tests" / "fixtures" / "query_benchmarks.json"
    assert FIXTURE_FILE.is_file()


def test_fixtures_cover_the_representative_query_shapes():
    cases = json.loads(FIXTURE_FILE.read_text(encoding="utf-8"))["benchmarks"]
    names = {case["name"] for case in cases}

    assert {
        "musician_missing_birthdate",
        "footballer_missing_description",
        "broad_topic_missing_birthdate",
        "politician_missing_description",
    } <= names
    for case in cases:
        assert {"name", "country", "topic", "task_type"} <= set(case)


def test_each_case_reports_duration_and_query_size():
    for case in load_benchmarks():
        result = benchmark_case(case, iterations=3, warmup=1)

        assert result["query_chars"] > 0
        assert result["query_bytes"] > 0
        assert 0 <= result["minimum_ms"] <= result["median_ms"]
        assert result["median_ms"] <= result["maximum_ms"]


def test_cli_prints_every_case(monkeypatch, capsys):
    monkeypatch.setattr(
        sys,
        "argv",
        ["benchmark_sparql_queries.py", "--iterations", "1", "--warmup", "0"],
    )

    main()

    output = capsys.readouterr().out
    for case in load_benchmarks():
        assert case["name"] in output
    assert "median=" in output
    assert "size=" in output
