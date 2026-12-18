import json
import sqlite3
from argparse import Namespace
from pathlib import Path

import pytest

import discover_tasks
from database.db import (
    DatabaseIntegrityError,
    assert_database_integrity,
    ensure_schema,
)
from discover_tasks import (
    _drain_queue,
    main,
    combo_aliases,
    concrete_pairs,
    expand_request_key,
    next_cursor,
    refresh_combo,
)
from services.cache_service import (
    BACKGROUND_REQUEST_PRIORITY,
    FOLLOWUP_REQUEST_PRIORITY,
    USER_REQUEST_PRIORITY,
    assert_task_pool_integrity,
    check_task_pool_integrity,
    count_pool_tasks,
    count_refresh_requests,
    count_orphaned_tasks,
    ensure_combo_state,
    get_combo_state,
    get_discovery_metrics,
    get_pool_page,
    get_task_ids,
    link_combo_tasks,
    make_search_key,
    pop_refresh_request_items,
    pop_refresh_requests,
    queue_refresh,
    record_discovery_metrics,
    save_tasks,
    set_combo_cursor,
)
from services.sparql_builder import QUERY_LIMIT
from utils.fetcher import FetchError


def bindings(count):
    return [
        {
            "item": {"value": f"http://www.wikidata.org/entity/Q{i}"},
            "itemLabel": {"value": f"Person {i}"},
            "topicName": {"value": "musicians"},
            "taskType": {"value": "missing_birthdate"},
        }
        for i in range(1, count + 1)
    ]


def seed_combo(key, country="nigeria", topic="musicians", task_type="missing_birthdate"):
    ensure_combo_state(key, country, topic, task_type)


def worker_args(**overrides):
    values = {
        "sleep": 0,
        "interval": 999999,
        "max_requests": 10,
        "poll": 0,
        "worker_max_queries": 2,
        "worker_sweep_queries": 2,
        "worldwide_sample_size": None,
        "concrete_combo_budget": None,
    }
    values.update(overrides)
    return Namespace(**values)


def test_concrete_pairs_expand_broad_filters():
    pairs = concrete_pairs("all", "any")

    assert ("musicians", "missing_genre") in pairs
    assert ("musicians", "missing_place_of_birth") in pairs
    assert ("writers", "missing_birthdate") in pairs
    assert ("writers", "missing_place_of_birth") in pairs
    assert ("writers", "missing_genre") not in pairs
    assert ("footballers", "missing_birthdate") in pairs
    assert ("footballers", "missing_genre") not in pairs
    assert len(pairs) == 36


def test_combo_aliases_cover_broad_and_narrow_keys():
    aliases = combo_aliases("Nigeria", "musicians", "missing_birthdate")

    assert "Nigeria|musicians|missing_birthdate|" in aliases
    assert "Nigeria|all|any|" in aliases
    assert len(aliases) == 4


def test_next_cursor_advances_only_on_a_full_batch():
    assert next_cursor(0, QUERY_LIMIT) == QUERY_LIMIT
    assert next_cursor(40, QUERY_LIMIT) == 60
    assert next_cursor(40, QUERY_LIMIT - 1) == 0


def test_expand_request_key_seeds_concrete_combos(temp_db):
    keys = expand_request_key("all|all|any")

    assert len(keys) == discover_tasks.WORLDWIDE_SAMPLE_SIZE
    assert len(set(keys)) == len(keys)
    assert all(get_combo_state(key) is not None for key in keys)

    all_keys = {
        make_search_key("All countries", topic, task_type)
        for topic, task_type in concrete_pairs("all", "any")
    }
    assert len(all_keys) == 36
    assert all(get_combo_state(key) is not None for key in all_keys)


def test_refresh_combo_adds_tasks_and_links_broad_aliases(temp_db, monkeypatch):
    key = "Nigeria|musicians|missing_birthdate|"
    seed_combo(key)
    monkeypatch.setattr("discover_tasks.run_query", lambda query: bindings(3))
    monkeypatch.setattr(
        "discover_tasks.filter_open_tasks", lambda tasks, **_: (list(tasks), [])
    )

    assert refresh_combo(key) is True
    assert len(get_pool_page(key)) == 3
    assert count_pool_tasks("Nigeria|all|any|") == 3

    state = get_combo_state(key)
    assert state["cursor"] == 0  # short batch: start over next cycle
    assert state["last_refresh"] is not None
    assert state["fail_count"] == 0


def test_refresh_combo_uses_successful_wdqs_fixture(temp_db, monkeypatch):
    fixture_path = (
        Path(__file__).resolve().parent
        / "fixtures" / "wdqs" / "successful_query.json"
    )
    fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
    bindings = fixture["results"]["bindings"]
    key = "Nigeria|musicians|missing_birthdate|"
    seed_combo(key)
    monkeypatch.setattr("discover_tasks.run_query", lambda query: bindings)
    monkeypatch.setattr(
        "discover_tasks.filter_open_tasks", lambda tasks, **_: (list(tasks), [])
    )

    assert refresh_combo(key) is True
    assert count_pool_tasks(key) == len(bindings)


def test_refresh_combo_advances_past_a_full_batch_and_deduplicates(
        temp_db, monkeypatch):
    key = "Nigeria|musicians|missing_birthdate|"
    seed_combo(key)
    monkeypatch.setattr("discover_tasks.run_query", lambda query: bindings(QUERY_LIMIT))
    monkeypatch.setattr(
        "discover_tasks.filter_open_tasks", lambda tasks, **_: (list(tasks), [])
    )

    assert refresh_combo(key) is True
    assert get_combo_state(key)["cursor"] == QUERY_LIMIT
    assert count_pool_tasks(key) == QUERY_LIMIT

    # The same head of the result set must not be added twice.
    assert refresh_combo(key) is True
    assert count_pool_tasks(key) == QUERY_LIMIT


def test_refresh_combo_failure_keeps_the_pool_and_records_failure(
        temp_db, monkeypatch):
    key = "Nigeria|musicians|missing_birthdate|"
    seed_combo(key)

    def failing(query):
        raise FetchError("WDQS down")

    monkeypatch.setattr("discover_tasks.run_query", failing)

    assert refresh_combo(key) is False
    state = get_combo_state(key)
    assert state["cursor"] == 0
    assert state["fail_count"] == 1
    assert state["last_refresh"] is None
    assert count_pool_tasks(key) == 0


def test_main_prioritises_queued_refresh_requests(temp_db, monkeypatch):
    monkeypatch.setattr("discover_tasks.refresh_countries", lambda: None)
    refreshed = []
    monkeypatch.setattr(
        "discover_tasks.refresh_combo",
        lambda key: refreshed.append(key) or True,
    )
    monkeypatch.setattr("discover_tasks.get_due_combo_keys", lambda interval: [])
    monkeypatch.setattr("discover_tasks.time.sleep", lambda seconds: None)
    monkeypatch.setattr(
        "sys.argv",
        ["discover_tasks.py", "--sleep", "0", "--interval", "999999"],
    )

    queue_refresh("Nigeria|musicians|missing_birthdate|")

    import discover_tasks
    discover_tasks.main()

    assert "Nigeria|musicians|missing_birthdate|" in refreshed
    assert len(refreshed) == 1


def test_main_refreshes_country_cache_in_the_background(temp_db, monkeypatch):
    calls = []
    monkeypatch.setattr(
        "discover_tasks.refresh_countries", lambda: calls.append(True)
    )
    monkeypatch.setattr("discover_tasks.seed_combos", lambda: set())
    monkeypatch.setattr("discover_tasks.pop_refresh_request_items", lambda limit: [])
    monkeypatch.setattr("discover_tasks.get_due_combo_keys", lambda interval: [])
    monkeypatch.setattr("discover_tasks.time.sleep", lambda seconds: None)
    monkeypatch.setattr(
        "sys.argv",
        ["discover_tasks.py", "--sleep", "0", "--interval", "999999"],
    )

    import discover_tasks
    discover_tasks.main()

    assert calls == [True]


def test_drain_queue_defers_extra_combos_for_the_next_cycle(temp_db, monkeypatch):
    monkeypatch.setattr(
        "discover_tasks.expand_request_key",
        lambda key: ["Nigeria|writers|missing_birthdate|",
                     "Nigeria|writers|missing_description|",
                     "Nigeria|writers|missing_reference|"],
    )
    monkeypatch.setattr("discover_tasks.refresh_combo", lambda key: True)
    monkeypatch.setattr("discover_tasks.time.sleep", lambda seconds: None)
    queue_refresh("Nigeria|writers|any|")

    ok, attempted = _drain_queue(set(), 10, 2, 0)

    assert (ok, attempted) == (2, 2)
    assert count_refresh_requests() == 1  # the third combo is deferred


def test_drain_queue_retries_failed_combos_later(temp_db, monkeypatch):
    monkeypatch.setattr(
        "discover_tasks.expand_request_key",
        lambda key: ["Nigeria|musicians|missing_birthdate|"],
    )
    monkeypatch.setattr("discover_tasks.refresh_combo", lambda key: False)
    monkeypatch.setattr("discover_tasks.time.sleep", lambda seconds: None)
    queue_refresh("Nigeria|musicians|missing_birthdate|")

    ok, attempted = _drain_queue(set(), 10, None, 0)

    assert (ok, attempted) == (0, 1)
    assert pop_refresh_requests() == []
    assert count_refresh_requests() == 1


def test_drain_queue_keeps_direct_selection_at_the_front(temp_db, monkeypatch):
    key = "Ghana|writers|missing_description|"
    monkeypatch.setattr("discover_tasks.expand_request_key", lambda key: [key])
    monkeypatch.setattr("discover_tasks.refresh_combo", lambda key: True)
    monkeypatch.setattr("discover_tasks.time.sleep", lambda seconds: None)
    monkeypatch.setattr("discover_tasks.DEFER_DELAY_SECONDS", 0)
    queue_refresh(key)

    _drain_queue(set(), 10, 0, 0)

    assert pop_refresh_request_items() == [
        {"combo_key": key, "priority": USER_REQUEST_PRIORITY}
    ]

def create_cleanup_test_tasks():
    tasks = [
        {
            "qid": "Q900001",
            "label": "Orphaned test person",
            "country": "Nigeria",
            "topic": "musicians",
            "taskType": "missing_birthdate",
            "message": "Missing date of birth",
            "action": "Add date of birth",
            "property": "P569",
            "difficulty": "beginner",
            "wikidataUrl": "https://www.wikidata.org/wiki/Q900001",
        },
        {
            "qid": "Q900002",
            "label": "Linked test person",
            "country": "Nigeria",
            "topic": "musicians",
            "taskType": "missing_birthdate",
            "message": "Missing date of birth",
            "action": "Add date of birth",
            "property": "P569",
            "difficulty": "beginner",
            "wikidataUrl": "https://www.wikidata.org/wiki/Q900002",
        },
    ]

    save_tasks(tasks)
    task_ids = get_task_ids(tasks)
    link_combo_tasks(
        "Nigeria|musicians|missing_birthdate|",
        [task_ids[1]],
        "2026-12-15T00:00:00+00:00",
    )


def test_cleanup_dry_run_does_not_delete_tasks(temp_db, monkeypatch):
    create_cleanup_test_tasks()

    monkeypatch.setattr(
        "sys.argv",
        ["discover_tasks.py", "--cleanup-orphaned"],
    )

    main()

    assert count_orphaned_tasks() == 1


def test_cleanup_apply_deletes_only_orphaned_tasks(temp_db, monkeypatch):
    create_cleanup_test_tasks()

    monkeypatch.setattr(
        "sys.argv",
        ["discover_tasks.py", "--cleanup-orphaned", "--apply"],
    )

    main()

    assert count_orphaned_tasks() == 0
    assert count_pool_tasks("Nigeria|musicians|missing_birthdate|") == 1

def test_sampling_controls_are_configurable_and_validated(monkeypatch):
    monkeypatch.delenv(discover_tasks.WORLDWIDE_SAMPLE_SIZE_ENV, raising=False)
    monkeypatch.delenv(discover_tasks.CONCRETE_COMBO_BUDGET_ENV, raising=False)

    assert discover_tasks.get_worldwide_sample_size() == (
        discover_tasks.WORLDWIDE_SAMPLE_SIZE
    )
    assert discover_tasks.get_concrete_combo_budget() == (
        discover_tasks.CONCRETE_COMBO_BUDGET
    )

    monkeypatch.setenv(discover_tasks.WORLDWIDE_SAMPLE_SIZE_ENV, "3")
    monkeypatch.setenv(discover_tasks.CONCRETE_COMBO_BUDGET_ENV, "4")

    assert discover_tasks.get_worldwide_sample_size() == 3
    assert discover_tasks.get_concrete_combo_budget() == 4
    assert discover_tasks.get_worldwide_sample_size(2) == 2
    assert discover_tasks.get_concrete_combo_budget(5) == 5

    with pytest.raises(ValueError, match="Worldwide sample size"):
        discover_tasks.get_worldwide_sample_size(0)
    with pytest.raises(ValueError, match="Concrete combo budget"):
        discover_tasks.get_concrete_combo_budget("many")


def test_sampling_controls_come_from_cli_arguments():
    controls = discover_tasks._sampling_controls(
        Namespace(worldwide_sample_size=2, concrete_combo_budget=10)
    )

    assert controls == {
        "worldwide_sample_size": 2,
        "concrete_combo_budget": 10,
    }


def test_expand_request_key_uses_context_sampling_controls(temp_db):
    token = discover_tasks._SAMPLING_CONTROLS.set({
        "worldwide_sample_size": 2,
        "concrete_combo_budget": 5,
    })
    try:
        keys = expand_request_key("all|all|any")
    finally:
        discover_tasks._SAMPLING_CONTROLS.reset(token)

    assert len(keys) == 2


def test_sampling_caps_bound_requests_and_rotate_fairly(
        temp_db, monkeypatch):
    monkeypatch.setenv(discover_tasks.WORLDWIDE_SAMPLE_SIZE_ENV, "2")
    monkeypatch.setenv(discover_tasks.CONCRETE_COMBO_BUDGET_ENV, "3")

    seeded_key = "All countries|musicians|missing_birthdate|"
    ensure_combo_state(
        seeded_key,
        "All countries",
        "musicians",
        "missing_birthdate",
    )
    set_combo_cursor(
        seeded_key,
        40,
        fetched_at="2026-01-01T00:00:00+00:00",
    )
    original_state = get_combo_state(seeded_key)

    first = expand_request_key("All countries|all|any|")
    second = expand_request_key("All countries|all|any|")

    assert len(first) == 2
    assert len(second) == 2
    assert set(first).isdisjoint(second)

    nigerian = expand_request_key("Nigeria|all|any|")
    assert len(nigerian) == 3  # concrete budget applies outside worldwide too

    capped = expand_request_key(
        "All countries|all|any|",
        concrete_combo_budget=10,
        worldwide_sample_size=4,
    )
    assert len(capped) == 4

    seen = set(first) | set(second) | set(capped)
    for _ in range(25):
        seen.update(expand_request_key("All countries|all|any|"))
    assert len(seen) == 36  # every concrete combo eventually sampled

    after_state = get_combo_state(seeded_key)
    assert after_state["cursor"] == original_state["cursor"] == 40
    assert after_state["last_refresh"] == original_state["last_refresh"]


def test_broad_request_sampling_caps_queries_without_unbounded_fanout(
        temp_db, monkeypatch):
    monkeypatch.setenv(discover_tasks.WORLDWIDE_SAMPLE_SIZE_ENV, "3")
    monkeypatch.setenv(discover_tasks.CONCRETE_COMBO_BUDGET_ENV, "20")
    monkeypatch.setattr("discover_tasks.time.sleep", lambda seconds: None)
    executed = []
    monkeypatch.setattr(
        "discover_tasks.refresh_combo",
        lambda key: executed.append(key) or True,
    )
    queue_refresh("All countries|all|any|")

    ok, attempted = _drain_queue(set(), 10, None, 0)

    assert attempted == 3
    assert ok == 3
    assert len(executed) == 3
    assert len(set(executed)) == 3
    assert count_refresh_requests() == 0

    monkeypatch.setenv(discover_tasks.CONCRETE_COMBO_BUDGET_ENV, "4")
    executed.clear()
    queue_refresh("Nigeria|all|any|")

    ok, attempted = _drain_queue(set(), 10, None, 0)

    assert attempted == 4
    assert ok == 4
    assert len(executed) == 4


def test_broad_sampling_preserves_user_priority_and_worker_query_cap(
        temp_db, monkeypatch):
    monkeypatch.setenv(discover_tasks.WORLDWIDE_SAMPLE_SIZE_ENV, "3")
    monkeypatch.setenv(discover_tasks.CONCRETE_COMBO_BUDGET_ENV, "3")
    monkeypatch.setattr("discover_tasks.time.sleep", lambda seconds: None)
    monkeypatch.setattr("discover_tasks.DEFER_DELAY_SECONDS", 0)
    executed = []
    monkeypatch.setattr(
        "discover_tasks.refresh_combo",
        lambda key: executed.append(key) or True,
    )
    broad_key = "Nigeria|all|any|"
    direct_key = "Ghana|writers|missing_description|"
    queue_refresh(broad_key, priority=BACKGROUND_REQUEST_PRIORITY)
    queue_refresh(direct_key, priority=USER_REQUEST_PRIORITY)

    ok, attempted = _drain_queue(set(), 10, 1, 0)

    assert attempted == 1
    assert executed == [direct_key]
    deferred = pop_refresh_request_items(limit=10)
    assert len(deferred) == 3
    assert {
        item["priority"] for item in deferred
    } == {FOLLOWUP_REQUEST_PRIORITY}

    next_user_key = "Kenya|politicians|missing_description|"
    queue_refresh(next_user_key, priority=USER_REQUEST_PRIORITY)
    ordered = pop_refresh_request_items(limit=10)
    assert ordered[0]["combo_key"] == next_user_key
    assert all(
        item["priority"] == FOLLOWUP_REQUEST_PRIORITY
        for item in ordered[1:]
    )


def test_worker_cycle_records_structured_metrics_and_tasks_saved(
        temp_db, monkeypatch, caplog):
    key = "Nigeria|musicians|missing_birthdate|"
    seed_combo(key)
    queue_refresh(key)
    monkeypatch.setattr("discover_tasks.run_query", lambda query: bindings(2))
    monkeypatch.setattr(
        "discover_tasks.filter_open_tasks",
        lambda tasks, **_: (list(tasks), []),
    )
    monkeypatch.setattr("discover_tasks.time.sleep", lambda seconds: None)
    caplog.set_level("INFO", logger="discover")
    last_routine = 1234567890.0

    metrics, updated_last = discover_tasks.run_worker_cycle(
        worker_args(), last_routine
    )

    assert updated_last == last_routine
    assert metrics["mode"] == "worker"
    assert metrics["query_count"] == 1
    assert metrics["successes"] == 1
    assert metrics["failures"] == 0
    assert metrics["queued_requests"] == 1
    assert metrics["queued_requests_remaining"] == 0
    assert metrics["tasks_saved"] == 2
    assert metrics["duration_ms"] >= 0
    assert metrics["query_duration_ms"] >= 0
    assert metrics["started_at"] <= metrics["finished_at"]
    assert get_discovery_metrics(limit=1)[0] == metrics
    assert count_pool_tasks(key) == 2

    log_messages = [
        record.getMessage()
        for record in caplog.records
        if "discovery_cycle_metrics" in record.getMessage()
    ]
    assert len(log_messages) == 1
    logged = json.loads(log_messages[0].split(" ", 1)[1])
    assert logged == metrics
    assert "secret" not in log_messages[0].lower()


def test_worker_cycle_records_failure_and_requeued_request(
        temp_db, monkeypatch):
    key = "Nigeria|musicians|missing_birthdate|"
    seed_combo(key)
    queue_refresh(key)

    def failing(query):
        raise FetchError("WDQS down")

    monkeypatch.setattr("discover_tasks.run_query", failing)
    monkeypatch.setattr("discover_tasks.time.sleep", lambda seconds: None)

    metrics, _ = discover_tasks.run_worker_cycle(
        worker_args(), last_routine=1234567890.0
    )

    assert metrics["query_count"] == 1
    assert metrics["successes"] == 0
    assert metrics["failures"] == 1
    assert metrics["tasks_saved"] == 0
    assert metrics["queued_requests"] == 1
    assert metrics["queued_requests_remaining"] == 1
    assert get_discovery_metrics(limit=1)[0] == metrics


def test_worker_cycle_sweep_records_query_and_task_metrics(
        temp_db, monkeypatch):
    key = "Nigeria|musicians|missing_birthdate|"
    seed_combo(key)
    monkeypatch.setattr(
        "discover_tasks.pop_refresh_request_items", lambda limit: []
    )
    monkeypatch.setattr(
        "discover_tasks.get_due_combo_keys", lambda interval: [key]
    )
    monkeypatch.setattr("discover_tasks.run_query", lambda query: bindings(1))
    monkeypatch.setattr(
        "discover_tasks.filter_open_tasks",
        lambda tasks, **_: (list(tasks), []),
    )
    monkeypatch.setattr("discover_tasks.time.sleep", lambda seconds: None)

    metrics, updated_last = discover_tasks.run_worker_cycle(
        worker_args(interval=0), last_routine=0.0
    )

    assert updated_last > 0
    assert metrics["query_count"] == 1
    assert metrics["successes"] == 1
    assert metrics["failures"] == 0
    assert metrics["queued_requests"] == 0
    assert metrics["tasks_saved"] == 1
    assert get_discovery_metrics(limit=1)[0] == metrics


def test_discovery_metrics_projects_allowlist_and_omits_secrets(temp_db):
    recorded = record_discovery_metrics({
        "mode": "worker",
        "duration_ms": 12.5,
        "query_count": 3,
        "query_duration_ms": 4.5,
        "successes": 2,
        "failures": 1,
        "queued_requests": 5,
        "queued_requests_remaining": 1,
        "tasks_saved": 7,
        "secret_key": "super-secret",
        "authorization": "Bearer secret-token",
        "raw_query": "SELECT ?item WHERE { ?item wdt:P569 ?date. }",
    })

    assert recorded["query_count"] == 3
    assert recorded["query_duration_ms"] == 4.5
    assert recorded["duration_ms"] == 12.5
    assert recorded["successes"] == 2
    assert recorded["failures"] == 1
    assert recorded["queued_requests"] == 5
    assert recorded["queued_requests_remaining"] == 1
    assert recorded["tasks_saved"] == 7
    assert "secret_key" not in recorded
    assert "authorization" not in recorded
    assert "raw_query" not in recorded

    stored = get_discovery_metrics(limit=1)[0]
    assert stored == recorded
    serialized = json.dumps(stored, sort_keys=True)
    assert "super-secret" not in serialized
    assert "secret-token" not in serialized
    assert "SELECT ?item" not in serialized


def test_show_metrics_cli_inspects_without_network(
        temp_db, monkeypatch, capsys):
    record_discovery_metrics({
        "mode": "worker",
        "query_count": 4,
        "successes": 3,
        "failures": 1,
        "tasks_saved": 6,
    })
    monkeypatch.setattr(
        "discover_tasks._refresh_country_cache",
        lambda: pytest.fail("metrics inspection must not refresh countries"),
    )
    monkeypatch.setattr(
        "discover_tasks.seed_combos",
        lambda: pytest.fail("metrics inspection must not seed combos"),
    )
    monkeypatch.setattr(
        "sys.argv", ["discover_tasks.py", "--show-metrics"]
    )

    discover_tasks.main()

    printed = json.loads(capsys.readouterr().out)
    assert len(printed) == 1
    assert printed[0]["query_count"] == 4
    assert printed[0]["failures"] == 1
    assert printed[0]["tasks_saved"] == 6


def test_single_run_main_records_cycle_metrics(temp_db, monkeypatch):
    monkeypatch.setattr("discover_tasks.refresh_countries", lambda: None)
    monkeypatch.setattr("discover_tasks.seed_combos", lambda: set())
    monkeypatch.setattr(
        "discover_tasks.pop_refresh_request_items", lambda limit: []
    )
    monkeypatch.setattr(
        "discover_tasks.get_due_combo_keys", lambda interval: []
    )
    monkeypatch.setattr("discover_tasks.time.sleep", lambda seconds: None)
    monkeypatch.setattr(
        "sys.argv",
        ["discover_tasks.py", "--sleep", "0", "--interval", "999999"],
    )

    discover_tasks.main()

    stored = get_discovery_metrics()
    assert len(stored) == 1
    assert stored[0]["mode"] == "single_run"
    assert stored[0]["query_count"] == 0
    assert stored[0]["successes"] == 0
    assert stored[0]["failures"] == 0
    assert stored[0]["tasks_saved"] == 0


def test_integrity_check_passes_on_task_pool_without_writing(
        temp_db, monkeypatch):
    ensure_schema()
    path = Path(temp_db)
    before_bytes = path.read_bytes()
    before_mtime = path.stat().st_mtime_ns
    monkeypatch.setattr(
        "database.db.ensure_schema",
        lambda: pytest.fail("integrity checks must not ensure/migrate schema"),
    )

    report = check_task_pool_integrity(temp_db)

    assert report["ok"] is True
    assert Path(report["database_path"]) == path
    assert report["integrity_check"] == ["ok"]
    assert report["foreign_key_violations"] == []
    assert report["task_pool_violations"] == []
    assert report["errors"] == []
    assert path.read_bytes() == before_bytes
    assert path.stat().st_mtime_ns == before_mtime


def test_integrity_check_missing_database_reports_path_without_creating(
        tmp_path, monkeypatch):
    missing = tmp_path / "missing.db"
    monkeypatch.setenv("SCOUT_DB_PATH", str(missing))

    report = check_task_pool_integrity()

    assert report["ok"] is False
    assert Path(report["database_path"]) == missing
    assert any(
        str(missing) in error and "does not exist" in error
        for error in report["errors"]
    )
    assert not missing.exists()

    with pytest.raises(DatabaseIntegrityError) as exc_info:
        assert_task_pool_integrity()
    assert str(missing) in str(exc_info.value)


def test_integrity_check_reports_foreign_key_and_task_pool_violations(
        temp_db):
    ensure_schema()
    conn = sqlite3.connect(temp_db)
    conn.execute(
        "INSERT INTO country_regions (country_qid, region_qid) "
        "VALUES ('Q999999', 'Q15')"
    )
    conn.execute(
        "INSERT INTO combo_tasks (combo_key, task_id, discovered_at) "
        "VALUES ('Nigeria|musicians|missing_birthdate|', 9999, "
        "'2026-01-01T00:00:00+00:00')"
    )
    conn.commit()
    conn.close()

    report = check_task_pool_integrity(temp_db)

    assert report["ok"] is False
    assert Path(report["database_path"]) == Path(temp_db)
    assert any(
        violation["table"] == "country_regions"
        and violation["parent"] == "countries"
        for violation in report["foreign_key_violations"]
    )
    assert report["task_pool_violations"] == [{
        "combo_key": "Nigeria|musicians|missing_birthdate|",
        "task_id": 9999,
    }]
    assert any(
        str(temp_db) in error and "foreign-key" in error
        for error in report["errors"]
    )
    assert any(
        str(temp_db) in error and "task-pool" in error
        for error in report["errors"]
    )

    with pytest.raises(DatabaseIntegrityError) as exc_info:
        assert_database_integrity(temp_db)
    assert str(temp_db) in str(exc_info.value)


def test_integrity_check_reports_corrupt_database_with_path(tmp_path):
    corrupt = tmp_path / "corrupt.db"
    corrupt.write_bytes(b"this is not a sqlite database")
    before = corrupt.read_bytes()

    report = check_task_pool_integrity(corrupt)

    assert report["ok"] is False
    assert Path(report["database_path"]) == corrupt
    assert any(str(corrupt) in error for error in report["errors"])
    assert corrupt.read_bytes() == before


def test_cli_check_integrity_succeeds_without_network(
        temp_db, monkeypatch, capsys):
    ensure_schema()
    monkeypatch.setattr(
        "discover_tasks._refresh_country_cache",
        lambda: pytest.fail("integrity checks must not refresh countries"),
    )
    monkeypatch.setattr(
        "discover_tasks.seed_combos",
        lambda: pytest.fail("integrity checks must not seed combos"),
    )
    monkeypatch.setattr(
        "sys.argv", ["discover_tasks.py", "--check-integrity"]
    )

    discover_tasks.main()

    report = json.loads(capsys.readouterr().out)
    assert report["ok"] is True
    assert Path(report["database_path"]) == Path(temp_db)
    assert report["integrity_check"] == ["ok"]


def test_cli_check_integrity_exits_nonzero_and_reports_path_on_failure(
        temp_db, monkeypatch, capsys):
    ensure_schema()
    conn = sqlite3.connect(temp_db)
    conn.execute(
        "INSERT INTO combo_tasks (combo_key, task_id, discovered_at) "
        "VALUES ('Nigeria|musicians|missing_birthdate|', 9999, "
        "'2026-01-01T00:00:00+00:00')"
    )
    conn.commit()
    conn.close()
    monkeypatch.setattr(
        "sys.argv", ["discover_tasks.py", "--check-integrity"]
    )

    with pytest.raises(SystemExit) as exc_info:
        discover_tasks.main()

    assert exc_info.value.code == 1
    report = json.loads(capsys.readouterr().out)
    assert report["ok"] is False
    assert Path(report["database_path"]) == Path(temp_db)
    assert report["task_pool_violations"] == [{
        "combo_key": "Nigeria|musicians|missing_birthdate|",
        "task_id": 9999,
    }]
    assert any(str(temp_db) in error for error in report["errors"])
