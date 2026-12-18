import sqlite3

from services.cache_service import (
    count_cached_tasks,
    get_cached_combos,
    get_cached_tasks,
    get_pool_page,
    get_task_ids,
    link_combo_tasks,
    make_search_key,
    replace_combo_tasks,
    save_tasks,
)


def make_task(qid="Q1", label="Test Person", difficulty="beginner", **overrides):
    task = {
        "qid": qid,
        "label": label,
        "country": "Nigeria",
        "topic": "musicians",
        "taskType": "missing_birthdate",
        "message": "Missing date of birth",
        "action": "Find and add a valid birth date",
        "property": "Date of Birth (P569)",
        "wikidataUrl": f"http://www.wikidata.org/entity/{qid}",
        "difficulty": difficulty,
        "hint": "try obituaries",
        "fetchedAt": None,
    }
    task.update(overrides)
    return task


def test_save_tasks_deduplicates_and_updates(temp_db):

    saved = save_tasks([make_task(), make_task(label="Updated Name")])
    assert saved == 2  # insert + update

    conn = sqlite3.connect(temp_db)
    rows = conn.execute("SELECT label FROM tasks WHERE qid = 'Q1'").fetchall()
    conn.close()

    assert len(rows) == 1
    assert rows[0][0] == "Updated Name"


def test_save_tasks_sets_fetched_at(temp_db):

    save_tasks([make_task()])

    conn = sqlite3.connect(temp_db)
    fetched_at = conn.execute("SELECT fetched_at FROM tasks").fetchone()[0]
    conn.close()

    assert fetched_at is not None


def test_get_cached_tasks_filters(temp_db):

    save_tasks([
        make_task(qid="Q1", difficulty="beginner"),
        make_task(qid="Q2", difficulty="intermediate"),
        make_task(qid="Q3", difficulty="beginner"),
    ])

    all_tasks = get_cached_tasks("Nigeria", "musicians", "missing_birthdate")
    beginners = get_cached_tasks("Nigeria", "musicians", "missing_birthdate", difficulty="beginner")
    wrong_combo = get_cached_tasks("Nigeria", "writers", "missing_birthdate")

    assert len(all_tasks) == 3
    assert len(beginners) == 2
    assert all(t["difficulty"] == "beginner" for t in beginners)
    assert wrong_combo == []


def test_get_cached_tasks_enriches_hint(temp_db):

    save_tasks([make_task()])

    tasks = get_cached_tasks("Nigeria", "musicians", "missing_birthdate")

    assert tasks[0]["hint"] is not None
    assert "fetchedAt" in tasks[0]


def test_description_language_metadata_persists_in_cache_and_pool(temp_db):
    french = make_task(
        qid="Q10",
        taskType="missing_description",
        message="Missing description",
        property="Description",
        language="fr",
    )
    catalog_default = make_task(
        qid="Q11",
        taskType="missing_description",
        message="Missing description",
        property="Description",
    )
    save_tasks([french, catalog_default])

    cached = get_cached_tasks(
        "Nigeria", "musicians", "missing_description"
    )
    assert {task["qid"]: task.get("language") for task in cached} == {
        "Q10": "fr",
        "Q11": "en",
    }

    key = make_search_key("Nigeria", "musicians", "missing_description")
    link_combo_tasks(key, get_task_ids([french, catalog_default]))
    pool = get_pool_page(key)
    assert {task["qid"]: task.get("language") for task in pool} == {
        "Q10": "fr",
        "Q11": "en",
    }


def test_get_cached_tasks_pagination(temp_db):

    save_tasks([make_task(qid=f"Q{i}") for i in range(25)])

    page1 = get_cached_tasks("Nigeria", "musicians", "missing_birthdate", limit=10, offset=0)
    page2 = get_cached_tasks("Nigeria", "musicians", "missing_birthdate", limit=10, offset=10)
    page3 = get_cached_tasks("Nigeria", "musicians", "missing_birthdate", limit=10, offset=20)

    assert len(page1) == 10
    assert len(page2) == 10
    assert len(page3) == 5

    qids = {t["qid"] for page in (page1, page2, page3) for t in page}
    assert len(qids) == 25


def test_count_cached_tasks(temp_db):

    save_tasks([
        make_task(qid="Q1", difficulty="beginner"),
        make_task(qid="Q2", difficulty="intermediate"),
    ])

    assert count_cached_tasks("Nigeria", "musicians", "missing_birthdate") == 2
    assert count_cached_tasks("Nigeria", "musicians", "missing_birthdate",
                              difficulty="beginner") == 1


def test_replace_combo_tasks_deletes_old_and_inserts_new(temp_db):

    save_tasks([make_task(qid="Q1"), make_task(qid="Q2")])

    replace_combo_tasks([make_task(qid="Q3"), make_task(qid="Q4")],
                        "Nigeria", "musicians", "missing_birthdate")

    tasks = get_cached_tasks("Nigeria", "musicians", "missing_birthdate")
    qids = {t["qid"] for t in tasks}

    assert qids == {"Q3", "Q4"}


def test_replace_combo_tasks_does_not_touch_other_combos(temp_db):

    save_tasks([
        make_task(qid="Q1"),
        make_task(qid="Q2", topic="writers"),
    ])

    replace_combo_tasks([make_task(qid="Q9")], "Nigeria", "musicians", "missing_birthdate")

    musicians = get_cached_tasks("Nigeria", "musicians", "missing_birthdate")
    writers = get_cached_tasks("Nigeria", "writers", "missing_birthdate")

    assert {t["qid"] for t in musicians} == {"Q9"}
    assert {t["qid"] for t in writers} == {"Q2"}


def test_get_cached_combos(temp_db):

    save_tasks([
        make_task(qid="Q1"),
        make_task(qid="Q2", topic="writers"),
    ])

    combos = get_cached_combos()

    assert ("Nigeria", "musicians", "missing_birthdate") in combos
    assert ("Nigeria", "writers", "missing_birthdate") in combos
