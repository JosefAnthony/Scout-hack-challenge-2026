from discover_tasks import (
    _drain_queue,
    combo_aliases,
    concrete_pairs,
    expand_request_key,
    next_cursor,
    refresh_combo,
)
from services.cache_service import (
    USER_REQUEST_PRIORITY,
    count_pool_tasks,
    count_refresh_requests,
    ensure_combo_state,
    get_combo_state,
    get_pool_page,
    pop_refresh_request_items,
    pop_refresh_requests,
    queue_refresh,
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


def test_concrete_pairs_expand_broad_filters():
    pairs = concrete_pairs("all", "any")

    assert ("musicians", "missing_genre") in pairs
    assert ("writers", "missing_birthdate") in pairs
    assert ("writers", "missing_genre") not in pairs
    assert ("footballers", "missing_birthdate") in pairs
    assert ("footballers", "missing_genre") not in pairs
    assert len(pairs) == 22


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

    assert len(keys) == 22
    assert all(get_combo_state(key) is not None for key in keys)


def test_refresh_combo_adds_tasks_and_links_broad_aliases(temp_db, monkeypatch):
    key = "Nigeria|musicians|missing_birthdate|"
    seed_combo(key)
    monkeypatch.setattr("discover_tasks.run_query", lambda query: bindings(3))
    monkeypatch.setattr(
        "discover_tasks.filter_open_tasks", lambda tasks: (list(tasks), [])
    )

    assert refresh_combo(key) is True
    assert len(get_pool_page(key)) == 3
    assert count_pool_tasks("Nigeria|all|any|") == 3

    state = get_combo_state(key)
    assert state["cursor"] == 0  # short batch: start over next cycle
    assert state["last_refresh"] is not None
    assert state["fail_count"] == 0


def test_refresh_combo_advances_past_a_full_batch_and_deduplicates(
        temp_db, monkeypatch):
    key = "Nigeria|musicians|missing_birthdate|"
    seed_combo(key)
    monkeypatch.setattr("discover_tasks.run_query", lambda query: bindings(QUERY_LIMIT))
    monkeypatch.setattr(
        "discover_tasks.filter_open_tasks", lambda tasks: (list(tasks), [])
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
