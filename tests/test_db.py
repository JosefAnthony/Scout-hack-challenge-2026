import sqlite3

from database.db import ensure_schema, get_db_path


def test_ensure_schema_creates_tables(temp_db):

    ensure_schema()

    conn = sqlite3.connect(temp_db)
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    columns = {row[1] for row in conn.execute("PRAGMA table_info(tasks)")}
    conn.close()

    assert "tasks" in tables
    assert "countries" in tables
    assert "task_searches" in tables
    assert "scout_visits" in tables
    assert "combo_state" in tables
    assert "seen_tasks" in tables
    assert "refresh_requests" in tables
    assert "combo_tasks" in tables
    assert "discovery_metrics" in tables
    assert "discovery_sampling" in tables
    assert "campaigns" in tables
    assert "campaign_task_types" in tables
    assert "campaign_publication_history" in tables

    assert "discovered_at" in columns
    assert "resolved_at" in columns


def test_ensure_schema_migrates_legacy_table(temp_db):

    conn = sqlite3.connect(temp_db)
    conn.execute("""
    CREATE TABLE tasks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        qid TEXT,
        label TEXT,
        country TEXT,
        topic TEXT,
        task_type TEXT,
        message TEXT,
        action TEXT,
        property TEXT,
        difficulty TEXT,
        wikidata_url TEXT,
        UNIQUE (qid, task_type)
    )
    """)
    conn.execute("""
    INSERT INTO tasks (qid, label, country, topic, task_type, difficulty, wikidata_url)
    VALUES ('Q42', 'Douglas Adams', 'nigeria', 'writers', 'missing_birthdate',
            'beginner', 'http://www.wikidata.org/entity/Q42')
    """)
    conn.commit()
    conn.close()

    ensure_schema()

    conn = sqlite3.connect(temp_db)
    columns = {row[1] for row in conn.execute("PRAGMA table_info(tasks)")}
    row = conn.execute(
        "SELECT qid, fetched_at, discovered_at, resolved_at "
        "FROM tasks WHERE qid = 'Q42'"
    ).fetchone()
    conn.close()

    assert "fetched_at" in columns
    assert "discovered_at" in columns
    assert "resolved_at" in columns
    assert row == ("Q42", None, None, None)


def test_ensure_schema_adds_unique_index_to_legacy_tasks_table(temp_db):

    conn = sqlite3.connect(temp_db)
    conn.execute("""
    CREATE TABLE tasks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        qid TEXT,
        label TEXT,
        country TEXT,
        topic TEXT,
        task_type TEXT,
        message TEXT,
        action TEXT,
        property TEXT,
        difficulty TEXT,
        wikidata_url TEXT
    )
    """)
    conn.executemany(
        "INSERT INTO tasks (qid, task_type, label) VALUES (?, ?, ?)",
        [
            ("Q42", "missing_birthdate", "old"),
            ("Q42", "missing_birthdate", "new"),
            ("Q43", "missing_description", "only"),
        ],
    )
    conn.commit()
    conn.close()

    ensure_schema()

    conn = sqlite3.connect(temp_db)
    unique_columns = [
        tuple(info[2] for info in conn.execute(f'PRAGMA index_info("{row[1]}")'))
        for row in conn.execute("PRAGMA index_list(tasks)")
        if row[2]
    ]
    conn.execute(
        "INSERT INTO tasks (qid, task_type, label) VALUES (?, ?, ?) "
        "ON CONFLICT(qid, task_type) DO UPDATE SET label = excluded.label",
        ("Q42", "missing_birthdate", "updated"),
    )
    conn.commit()
    rows = conn.execute("SELECT qid, task_type, label FROM tasks ORDER BY qid").fetchall()
    conn.close()

    assert ("qid", "task_type") in unique_columns
    assert rows == [
        ("Q42", "missing_birthdate", "updated"),
        ("Q43", "missing_description", "only"),
    ]


def test_ensure_schema_is_idempotent(temp_db):

    ensure_schema()
    ensure_schema()

    conn = sqlite3.connect(temp_db)
    indexes = [row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='tasks'")]
    conn.close()

    assert indexes.count("idx_tasks_combo") == 1


def test_ensure_schema_migrates_campaign_publication_status(temp_db):
    conn = sqlite3.connect(temp_db)
    conn.execute("""
    CREATE TABLE campaigns (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        description TEXT NOT NULL,
        country TEXT NOT NULL,
        geographic_scope TEXT NOT NULL,
        topic TEXT NOT NULL,
        position INTEGER NOT NULL
    )
    """)
    conn.execute("""
    INSERT INTO campaigns
        (id, name, description, country, geographic_scope, topic, position)
    VALUES ('legacy_campaign', 'Legacy', 'Existing campaign', 'nigeria',
            'Nigeria', 'musicians', 0)
    """)
    conn.commit()
    conn.close()

    ensure_schema()

    conn = sqlite3.connect(temp_db)
    columns = {row[1] for row in conn.execute("PRAGMA table_info(campaigns)")}
    published = conn.execute(
        "SELECT is_published FROM campaigns WHERE id = 'legacy_campaign'"
    ).fetchone()[0]
    legacy_dates = conn.execute(
        "SELECT start_date, end_date FROM campaigns WHERE id = 'legacy_campaign'"
    ).fetchone()
    conn.close()

    assert "is_published" in columns
    assert {
        "start_date", "end_date", "image_url", "updated_at", "updated_by",
        "revision",
    } <= columns
    assert published == 1
    assert legacy_dates == (None, None)
