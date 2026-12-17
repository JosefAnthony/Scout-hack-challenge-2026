import sqlite3
from contextlib import contextmanager

import pytest

from database.db import ensure_schema
from migrations import runner
from migrations import (
    MIGRATIONS,
    MigrationError,
    apply_migrations,
    format_migration_status,
    get_applied_migrations,
    get_pending_migrations,
    migration_status,
    rollback_migration,
    rollback_to,
)
from migrations.__main__ import main


ALL_VERSIONS = [migration.version for migration in MIGRATIONS]
CAMPAIGN_COLUMNS = {
    "id",
    "name",
    "description",
    "country",
    "geographic_scope",
    "topic",
    "event",
    "start_date",
    "end_date",
    "status",
    "image_url",
    "position",
    "is_published",
    "updated_at",
    "updated_by",
    "revision",
}
CAMPAIGN_TABLES = {
    "campaigns",
    "campaign_task_types",
    "campaign_publication_history",
    "campaign_analytics_daily",
}


@contextmanager
def _connect(db_path):
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def _table_names(conn):
    return {
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        )
    }


def _index_names(conn):
    return {
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'index'"
        )
    }


def _columns(conn, table):
    return {
        row[1] for row in conn.execute(f"PRAGMA table_info({table})")
    }


def test_apply_migrations_creates_campaign_schema_on_disposable_db(tmp_path):
    db_path = tmp_path / "fresh.db"

    applied = apply_migrations(db_path)

    assert applied == ALL_VERSIONS
    with _connect(db_path) as conn:
        tables = _table_names(conn)
        columns = _columns(conn, "campaigns")
        indexes = _index_names(conn)
        ledger = conn.execute(
            "SELECT version, description, applied_at "
            "FROM schema_migrations ORDER BY version"
        ).fetchall()
        assert CAMPAIGN_TABLES <= tables
        assert "schema_migrations" in tables
        assert columns == CAMPAIGN_COLUMNS
        assert "idx_campaign_publication_history_campaign" in indexes
        assert "idx_campaign_analytics_retention" in indexes
        assert [row["version"] for row in ledger] == ALL_VERSIONS
        assert all(row["description"] for row in ledger)
        assert all(row["applied_at"] for row in ledger)
        assert _columns(conn, "campaign_task_types") == {
            "campaign_id",
            "task_type",
            "position",
        }
        assert _columns(conn, "campaign_publication_history") == {
            "id",
            "campaign_id",
            "action",
            "actor_username",
            "changed_at",
        }
        assert _columns(conn, "campaign_analytics_daily") == {
            "campaign_id",
            "metric",
            "metric_date",
            "event_count",
        }


def test_migrations_are_idempotent_and_status_reports_applied(tmp_path):
    db_path = tmp_path / "idempotent.db"

    apply_migrations(db_path)
    assert apply_migrations(db_path) == []

    with _connect(db_path) as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM schema_migrations"
        ).fetchone()[0]
    assert count == len(ALL_VERSIONS)
    assert get_pending_migrations(db_path) == []
    assert [
        migration["version"]
        for migration in get_applied_migrations(db_path)
    ] == ALL_VERSIONS

    status = migration_status(db_path)
    assert all(item["applied"] for item in status)
    assert all(item["applied_at"] for item in status)
    output = format_migration_status(db_path)
    for version in ALL_VERSIONS:
        assert version in output
    assert "pending" not in output


def test_upgrade_preserves_legacy_campaign_rows_and_task_types(tmp_path):
    db_path = tmp_path / "legacy.db"
    with _connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE campaigns (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                description TEXT NOT NULL,
                country TEXT NOT NULL,
                geographic_scope TEXT NOT NULL,
                topic TEXT NOT NULL,
                position INTEGER NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE campaign_task_types (
                campaign_id TEXT NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
                task_type TEXT NOT NULL,
                position INTEGER NOT NULL,
                PRIMARY KEY (campaign_id, task_type),
                UNIQUE (campaign_id, position)
            )
            """
        )
        conn.execute(
            """
            INSERT INTO campaigns
                (id, name, description, country, geographic_scope, topic, position)
            VALUES ('legacy_campaign', 'Legacy', 'Existing campaign', 'nigeria',
                    'Nigeria', 'musicians', 0)
            """
        )
        conn.execute(
            """
            INSERT INTO campaign_task_types (campaign_id, task_type, position)
            VALUES ('legacy_campaign', 'missing_birthdate', 0)
            """
        )

    applied = apply_migrations(db_path)

    assert applied == ALL_VERSIONS
    with _connect(db_path) as conn:
        assert _columns(conn, "campaigns") == CAMPAIGN_COLUMNS
        campaign = conn.execute(
            "SELECT * FROM campaigns WHERE id = 'legacy_campaign'"
        ).fetchone()
        assert campaign["name"] == "Legacy"
        assert campaign["description"] == "Existing campaign"
        assert campaign["position"] == 0
        assert campaign["status"] == "published"
        assert campaign["is_published"] == 1
        assert campaign["start_date"] is None
        assert campaign["end_date"] is None
        assert campaign["image_url"] is None
        assert campaign["updated_at"] is None
        assert campaign["updated_by"] is None
        assert campaign["revision"] == 1
        task_types = conn.execute(
            "SELECT campaign_id, task_type, position "
            "FROM campaign_task_types"
        ).fetchall()
        assert [tuple(row) for row in task_types] == [
            ("legacy_campaign", "missing_birthdate", 0)
        ]
        assert CAMPAIGN_TABLES <= _table_names(conn)


def test_current_schema_without_ledger_is_adopted_without_data_loss(tmp_path):
    db_path = tmp_path / "preledger.db"
    with _connect(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE campaigns (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                description TEXT NOT NULL,
                country TEXT NOT NULL,
                geographic_scope TEXT NOT NULL,
                topic TEXT NOT NULL,
                start_date TEXT,
                end_date TEXT,
                image_url TEXT,
                position INTEGER NOT NULL,
                is_published INTEGER NOT NULL DEFAULT 1,
                updated_at TEXT,
                updated_by TEXT,
                revision INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE campaign_task_types (
                campaign_id TEXT NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
                task_type TEXT NOT NULL,
                position INTEGER NOT NULL,
                PRIMARY KEY (campaign_id, task_type),
                UNIQUE (campaign_id, position)
            );
            CREATE TABLE campaign_publication_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                campaign_id TEXT NOT NULL REFERENCES campaigns(id),
                action TEXT NOT NULL CHECK (action IN ('published', 'unpublished')),
                actor_username TEXT NOT NULL,
                changed_at TEXT NOT NULL
            );
            CREATE TABLE campaign_analytics_daily (
                campaign_id TEXT NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
                metric TEXT NOT NULL CHECK (
                    metric IN ('campaign_view', 'task_open')
                ),
                metric_date TEXT NOT NULL,
                event_count INTEGER NOT NULL DEFAULT 0 CHECK (event_count >= 0),
                PRIMARY KEY (campaign_id, metric, metric_date)
            );
            INSERT INTO campaigns
                (id, name, description, country, geographic_scope, topic,
                 start_date, end_date, image_url, position, is_published,
                 updated_at, updated_by, revision)
            VALUES ('c1', 'Existing', 'Saved campaign', 'nigeria', 'Nigeria',
                    'musicians', '2026-01-01', '2026-12-31',
                    'https://upload.wikimedia.org/example.jpg', 0, 0,
                    '2026-02-01T00:00:00+00:00', 'EditorOne', 4);
            INSERT INTO campaign_task_types (campaign_id, task_type, position)
            VALUES ('c1', 'missing_description', 0);
            INSERT INTO campaign_publication_history
                (campaign_id, action, actor_username, changed_at)
            VALUES ('c1', 'unpublished', 'EditorOne', '2026-02-01T00:00:00+00:00');
            INSERT INTO campaign_analytics_daily
                (campaign_id, metric, metric_date, event_count)
            VALUES ('c1', 'campaign_view', '2026-02-01', 7);
            """
        )
        assert "schema_migrations" not in _table_names(conn)

    applied = apply_migrations(db_path)

    assert applied == ALL_VERSIONS
    with _connect(db_path) as conn:
        campaign = conn.execute(
            "SELECT * FROM campaigns WHERE id = 'c1'"
        ).fetchone()
        assert campaign["is_published"] == 0
        assert campaign["revision"] == 4
        assert campaign["updated_by"] == "EditorOne"
        assert campaign["image_url"].endswith("example.jpg")
        assert conn.execute(
            "SELECT event_count FROM campaign_analytics_daily "
            "WHERE campaign_id = 'c1' AND metric = 'campaign_view'"
        ).fetchone()[0] == 7
        assert conn.execute(
            "SELECT actor_username FROM campaign_publication_history "
            "WHERE campaign_id = 'c1'"
        ).fetchone()[0] == "EditorOne"
        assert "idx_campaign_analytics_retention" in _index_names(conn)


def test_incompatible_legacy_campaign_table_fails_safely(tmp_path):
    db_path = tmp_path / "broken_legacy.db"
    with _connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE campaigns (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                description TEXT NOT NULL,
                country TEXT NOT NULL,
                geographic_scope TEXT NOT NULL,
                topic TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "INSERT INTO campaigns VALUES "
            "('broken', 'Broken', 'Missing position', 'nigeria', 'Nigeria', 'musicians')"
        )

    with pytest.raises(MigrationError, match="missing required column"):
        apply_migrations(db_path)

    with _connect(db_path) as conn:
        assert _table_names(conn) == {"campaigns"}
        assert conn.execute("SELECT COUNT(*) FROM campaigns").fetchone()[0] == 1
        assert "is_published" not in _columns(conn, "campaigns")


def test_rollback_reverses_applied_migrations_and_can_reapply(tmp_path):
    db_path = tmp_path / "rollback.db"
    apply_migrations(db_path)

    rolled_back = rollback_to(db_path, "002_campaign_publication_history")

    assert rolled_back == [
        "004_campaign_event",
        "003_campaign_analytics_daily",
    ]
    with _connect(db_path) as conn:
        assert "campaign_analytics_daily" not in _table_names(conn)
        assert "idx_campaign_analytics_retention" not in _index_names(conn)
        assert "campaign_publication_history" in _table_names(conn)
        assert [
            row[0]
            for row in conn.execute(
                "SELECT version FROM schema_migrations ORDER BY version"
            )
        ] == ALL_VERSIONS[:2]

    rolled_back = rollback_to(db_path, "base")

    assert rolled_back == ALL_VERSIONS[1::-1]
    with _connect(db_path) as conn:
        assert not (CAMPAIGN_TABLES & _table_names(conn))
        assert conn.execute(
            "SELECT COUNT(*) FROM schema_migrations"
        ).fetchone()[0] == 0
    assert get_pending_migrations(db_path) == ALL_VERSIONS

    assert apply_migrations(db_path) == ALL_VERSIONS
    with _connect(db_path) as conn:
        assert CAMPAIGN_TABLES <= _table_names(conn)

    assert rollback_migration(db_path, "004_campaign_event") == [
        "004_campaign_event"
    ]
    assert rollback_migration(db_path, "003_campaign_analytics_daily") == [
        "003_campaign_analytics_daily"
    ]
    with pytest.raises(MigrationError, match="Roll back newer"):
        rollback_migration(db_path, "001_campaign_management_tables")


def test_unknown_migration_targets_raise_migration_errors(tmp_path):
    db_path = tmp_path / "unknown_targets.db"

    with pytest.raises(MigrationError, match="Unknown migration target"):
        apply_migrations(db_path, "999_missing")
    with pytest.raises(MigrationError, match="Unknown rollback target"):
        rollback_to(db_path, "999_missing")
    assert get_applied_migrations(db_path) == []


def test_failed_migration_batch_is_rolled_back_atomically(
    tmp_path, monkeypatch
):
    db_path = tmp_path / "atomic_apply.db"

    def first_upgrade(conn):
        conn.execute("CREATE TABLE migration_batch_one (id INTEGER PRIMARY KEY)")

    def failing_upgrade(conn):
        conn.execute("CREATE TABLE migration_batch_two (id INTEGER PRIMARY KEY)")
        raise RuntimeError("simulated failure")

    def second_upgrade(conn):
        conn.execute("CREATE TABLE migration_batch_two (id INTEGER PRIMARY KEY)")

    def noop(_conn):
        return None

    broken = (
        runner.Migration("001_first", "First", first_upgrade, noop),
        runner.Migration("002_second", "Second", failing_upgrade, noop),
    )
    monkeypatch.setattr(runner, "MIGRATIONS", broken)

    with pytest.raises(MigrationError, match="rolled back"):
        apply_migrations(db_path)

    with _connect(db_path) as conn:
        tables = _table_names(conn)
        assert "migration_batch_one" not in tables
        assert "migration_batch_two" not in tables
        assert "schema_migrations" not in tables

    fixed = (
        runner.Migration("001_first", "First", first_upgrade, noop),
        runner.Migration("002_second", "Second", second_upgrade, noop),
    )
    monkeypatch.setattr(runner, "MIGRATIONS", fixed)

    assert apply_migrations(db_path) == ["001_first", "002_second"]
    with _connect(db_path) as conn:
        tables = _table_names(conn)
        assert {"migration_batch_one", "migration_batch_two"} <= tables


def test_failed_rollback_batch_restores_schema_and_ledger(tmp_path, monkeypatch):
    db_path = tmp_path / "atomic_rollback.db"

    def create_one(conn):
        conn.execute("CREATE TABLE rollback_batch_one (id INTEGER PRIMARY KEY)")

    def create_two(conn):
        conn.execute("CREATE TABLE rollback_batch_two (id INTEGER PRIMARY KEY)")

    def drop_one(conn):
        conn.execute("DROP TABLE rollback_batch_one")

    def failing_drop_one(conn):
        conn.execute("DROP TABLE rollback_batch_one")
        raise RuntimeError("simulated rollback failure")

    def drop_two(conn):
        conn.execute("DROP TABLE rollback_batch_two")

    migrations = (
        runner.Migration("001_first", "First", create_one, drop_one),
        runner.Migration("002_second", "Second", create_two, drop_two),
    )
    monkeypatch.setattr(runner, "MIGRATIONS", migrations)
    assert apply_migrations(db_path) == ["001_first", "002_second"]

    broken_downgrades = (
        runner.Migration("001_first", "First", create_one, failing_drop_one),
        runner.Migration("002_second", "Second", create_two, drop_two),
    )
    monkeypatch.setattr(runner, "MIGRATIONS", broken_downgrades)

    with pytest.raises(MigrationError, match="undone"):
        rollback_to(db_path, "base")

    with _connect(db_path) as conn:
        assert {"rollback_batch_one", "rollback_batch_two"} <= _table_names(conn)
        assert [
            row[0]
            for row in conn.execute(
                "SELECT version FROM schema_migrations ORDER BY version"
            )
        ] == ["001_first", "002_second"]


def test_ensure_schema_applies_campaign_migrations(temp_db):
    ensure_schema()

    with _connect(temp_db) as conn:
        assert CAMPAIGN_TABLES <= _table_names(conn)
        applied = [
            row[0]
            for row in conn.execute(
                "SELECT version FROM schema_migrations ORDER BY version"
            )
        ]
    assert applied == ALL_VERSIONS


def test_cli_upgrade_status_and_rollback_on_disposable_db(tmp_path, capsys):
    db_path = str(tmp_path / "cli.db")

    assert main(["--db", db_path, "status"]) == 0
    assert "pending" in capsys.readouterr().out

    assert main(
        ["--db", db_path, "upgrade", "002_campaign_publication_history"]
    ) == 0
    out = capsys.readouterr().out
    assert "001_campaign_management_tables" in out
    assert "002_campaign_publication_history" in out
    assert "003_campaign_analytics_daily" not in out

    assert main(["--db", db_path, "status"]) == 0
    status_output = capsys.readouterr().out
    assert "003_campaign_analytics_daily  pending" in status_output

    assert main(["--db", db_path, "upgrade"]) == 0
    assert "003_campaign_analytics_daily" in capsys.readouterr().out
    assert main(["--db", db_path, "upgrade"]) == 0
    assert "already up to date" in capsys.readouterr().out

    assert main(["--db", db_path, "rollback", "--to", "base"]) == 0
    rollback_output = capsys.readouterr().out
    assert "003_campaign_analytics_daily" in rollback_output
    assert "001_campaign_management_tables" in rollback_output

    assert main(["--db", db_path, "rollback", "--to", "999_missing"]) == 1
    error = capsys.readouterr()
    assert "Migration error" in error.err
