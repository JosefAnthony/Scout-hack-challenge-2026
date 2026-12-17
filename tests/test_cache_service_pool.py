from services.cache_service import (
    FOLLOWUP_REQUEST_PRIORITY,
    USER_REQUEST_PRIORITY,
    count_pool_tasks,
    ensure_combo_state,
    filter_unseen,
    get_combo_state,
    get_due_combo_keys,
    get_pool_page,
    get_task_ids,
    link_combo_tasks,
    mark_resolved,
    mark_resolved_after_write,
    pop_refresh_request_items,
    pop_refresh_requests,
    queue_refresh,
    record_seen,
    retry_refresh,
    save_tasks,
    set_combo_cursor,
)


def make_task(qid="Q1", task_type="missing_birthdate", **overrides):
    task = {
        "qid": qid,
        "label": f"Person {qid}",
        "country": "Nigeria",
        "topic": "musicians",
        "taskType": task_type,
        "message": "Missing date of birth",
        "action": "Add a birth date",
        "property": "Date of Birth (P569)",
        "wikidataUrl": f"http://www.wikidata.org/entity/{qid}",
        "difficulty": "beginner",
        "fetchedAt": None,
    }
    task.update(overrides)
    return task


def seed_pool(key, count):
    tasks = [make_task(qid=f"Q{i}") for i in range(1, count + 1)]
    save_tasks(tasks)
    link_combo_tasks(key, get_task_ids(tasks))
    return tasks


def test_pool_page_uses_a_keyset_cursor(temp_db):
    key = "Nigeria|musicians|missing_birthdate|"
    seed_pool(key, 25)

    first = get_pool_page(key, None, 10)
    second = get_pool_page(key, first[-1]["id"], 10)

    assert len(first) == 10
    assert len(second) == 10
    assert not ({t["qid"] for t in first} & {t["qid"] for t in second})
    assert count_pool_tasks(key) == 25
    assert all("id" in task and "discoveredAt" in task for task in first)


def test_mark_resolved_removes_a_task_from_every_combo(temp_db):
    narrow = "Nigeria|musicians|missing_birthdate|"
    broad = "Nigeria|all|any|"
    tasks = seed_pool(narrow, 2)
    link_combo_tasks(broad, get_task_ids(tasks))

    changed = mark_resolved([("Q1", "missing_birthdate")])

    assert changed >= 1
    assert {t["qid"] for t in get_pool_page(narrow)} == {"Q2"}
    assert {t["qid"] for t in get_pool_page(broad)} == {"Q2"}


def test_seen_tasks_are_not_returned_again(temp_db):
    key = "Nigeria|musicians|missing_birthdate|"
    tasks = [make_task(qid="Q1"), make_task(qid="Q2")]

    record_seen(key, ["Q1"])
    unseen = filter_unseen(key, tasks)

    assert [task["qid"] for task in unseen] == ["Q2"]


def test_combo_state_tracks_a_cursor_and_failures(temp_db):
    key = "Nigeria|musicians|missing_birthdate|"
    ensure_combo_state(key, "nigeria", "musicians", "missing_birthdate")

    set_combo_cursor(key, 20, success=True)
    assert get_combo_state(key)["cursor"] == 20
    assert get_combo_state(key)["fail_count"] == 0

    set_combo_cursor(key, 20, success=False)
    assert get_combo_state(key)["cursor"] == 20
    assert get_combo_state(key)["fail_count"] == 1


def test_due_combos_exclude_recently_refreshed_ones(temp_db):
    refreshed = "Nigeria|musicians|missing_birthdate|"
    pending = "Nigeria|writers|missing_birthdate|"
    for key, topic in ((refreshed, "musicians"), (pending, "writers")):
        ensure_combo_state(key, "nigeria", topic, "missing_birthdate")

    set_combo_cursor(refreshed, 20, success=True)
    due = get_due_combo_keys(3600)

    assert pending in due
    assert refreshed not in due


def test_refresh_requests_are_drained_once(temp_db):
    queue_refresh("Nigeria|musicians|missing_birthdate|")
    queue_refresh("Nigeria|musicians|missing_birthdate|")

    from services.cache_service import count_refresh_requests
    assert count_refresh_requests() == 1

    assert pop_refresh_requests() == ["Nigeria|musicians|missing_birthdate|"]
    assert pop_refresh_requests() == []


def test_deferred_refresh_is_not_popped_until_it_is_due(temp_db):
    retry_refresh("Nigeria|musicians|missing_birthdate|", 300)

    from services.cache_service import count_refresh_requests
    assert count_refresh_requests() == 1
    assert pop_refresh_requests() == []


def test_user_requests_are_drained_before_deferred_backlog(temp_db):
    retry_refresh("Old backlog|all|any|", 0, FOLLOWUP_REQUEST_PRIORITY)
    queue_refresh("Ghana|writers|missing_description|")

    assert pop_refresh_requests(limit=1) == ["Ghana|writers|missing_description|"]
    assert pop_refresh_requests() == ["Old backlog|all|any|"]


def test_retry_keeps_a_direct_request_at_the_front(temp_db):
    key = "Kenya|politicians|missing_reference|"
    queue_refresh(key)

    retry_refresh(key, 0, FOLLOWUP_REQUEST_PRIORITY)

    assert pop_refresh_request_items() == [
        {"combo_key": key, "priority": USER_REQUEST_PRIORITY}
    ]


def test_confirmed_write_resolves_task_from_pool(temp_db):
    key = "Nigeria|musicians|missing_birthdate|"
    seed_pool(key, 2)

    changed = mark_resolved_after_write(
        [("Q1", "missing_birthdate")],
        True,
    )

    assert changed >= 1
    assert {task["qid"] for task in get_pool_page(key)} == {"Q2"}


def test_failed_write_does_not_resolve_task(temp_db):
    key = "Nigeria|musicians|missing_birthdate|"
    seed_pool(key, 1)

    changed = mark_resolved_after_write(
        [("Q1", "missing_birthdate")],
        False,
    )

    assert changed == 0
    assert {task["qid"] for task in get_pool_page(key)} == {"Q1"}


def test_uncertain_write_does_not_resolve_task(temp_db):
    key = "Nigeria|musicians|missing_birthdate|"
    seed_pool(key, 1)

    changed = mark_resolved_after_write(
        [("Q1", "missing_birthdate")],
        None,
    )

    assert changed == 0
    assert {task["qid"] for task in get_pool_page(key)} == {"Q1"}
