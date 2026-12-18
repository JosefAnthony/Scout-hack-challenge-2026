"""Versioned SQLite schema migrations for Scout.

Migration scripts live in ``migrations/versions`` and expose ``VERSION``,
``DESCRIPTION``, ``upgrade(conn)``, and ``downgrade(conn)``. The runner tracks
applied versions in ``schema_migrations`` and executes each pending batch in a
SQLite savepoint, so a failed migration leaves the database unchanged.
"""

import importlib
import logging
import os
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

logger = logging.getLogger(__name__)

VERSIONS_DIR = Path(__file__).resolve().parent / "versions"

MIGRATIONS_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version TEXT PRIMARY KEY,
    description TEXT NOT NULL,
    applied_at TEXT NOT NULL
)
"""


class MigrationError(RuntimeError):
    """Raised when a migration cannot be applied or rolled back safely."""


@dataclass(frozen=True)
class Migration:
    version: str
    description: str
    upgrade: Callable[[sqlite3.Connection], None]
    downgrade: Callable[[sqlite3.Connection], None]


def _load_migrations() -> tuple[Migration, ...]:
    migrations = []
    seen_versions = set()
    for path in sorted(VERSIONS_DIR.glob("[0-9][0-9][0-9]_*.py")):
        module = importlib.import_module(
            f"{__package__}.versions.{path.stem}"
        )
        version = getattr(module, "VERSION", path.stem)
        if version != path.stem:
            raise MigrationError(
                f"Migration module {path.name} declares VERSION {version!r}; "
                f"expected {path.stem!r}."
            )
        if version in seen_versions:
            raise MigrationError(f"Duplicate migration version: {version}")
        seen_versions.add(version)
        migrations.append(
            Migration(
                version=version,
                description=getattr(module, "DESCRIPTION", ""),
                upgrade=module.upgrade,
                downgrade=module.downgrade,
            )
        )
    migrations.sort(key=lambda migration: migration.version)
    return tuple(migrations)


MIGRATIONS = _load_migrations()


@contextmanager
def _connection_scope(target):
    """Accept an open sqlite3 connection or a database path."""
    if isinstance(target, sqlite3.Connection):
        yield target
        return

    db_path = os.fspath(target)
    if db_path != ":memory:":
        parent = os.path.dirname(os.path.abspath(db_path))
        os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@contextmanager
def _savepoint(conn, name):
    conn.execute(f"SAVEPOINT {name}")
    try:
        yield
    except Exception:
        conn.execute(f"ROLLBACK TO SAVEPOINT {name}")
        conn.execute(f"RELEASE SAVEPOINT {name}")
        raise
    else:
        conn.execute(f"RELEASE SAVEPOINT {name}")


def _table_exists(conn, table):
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        (table,),
    ).fetchone()
    return row is not None


def _ensure_migrations_table(conn):
    conn.execute(MIGRATIONS_TABLE_SQL)


def _applied_rows(conn):
    if not _table_exists(conn, "schema_migrations"):
        return []
    rows = conn.execute(
        "SELECT version, description, applied_at FROM schema_migrations"
    ).fetchall()
    return [
        {
            "version": row[0],
            "description": row[1],
            "applied_at": row[2],
        }
        for row in rows
    ]


def _applied_versions(conn):
    return {row["version"] for row in _applied_rows(conn)}


def _migration_index(version):
    for index, migration in enumerate(MIGRATIONS):
        if migration.version == version:
            return index
    return None


def get_applied_migrations(target):
    """Return applied migration records in migration order."""
    with _connection_scope(target) as conn:
        rows_by_version = {
            row["version"]: row for row in _applied_rows(conn)
        }
    return [
        rows_by_version[migration.version]
        for migration in MIGRATIONS
        if migration.version in rows_by_version
    ]


def get_pending_migrations(target):
    """Return migration versions that have not been applied yet."""
    with _connection_scope(target) as conn:
        applied = _applied_versions(conn)
    return [
        migration.version
        for migration in MIGRATIONS
        if migration.version not in applied
    ]


def apply_migrations(target, target_version=None):
    """Apply pending migrations, optionally stopping at ``target_version``.

    ``target`` may be a SQLite database path or an existing connection. The
    returned list contains versions applied by this call. Applying an already
    up-to-date database is a no-op.
    """
    if target_version is not None:
        target_index = _migration_index(target_version)
        if target_index is None:
            raise MigrationError(
                f"Unknown migration target: {target_version}"
            )
        migrations = MIGRATIONS[: target_index + 1]
    else:
        migrations = MIGRATIONS

    applied_now = []
    with _connection_scope(target) as conn:
        batch_name = "migration_apply_batch"
        try:
            with _savepoint(conn, batch_name):
                _ensure_migrations_table(conn)
                applied = _applied_versions(conn)
                pending = [
                    migration
                    for migration in migrations
                    if migration.version not in applied
                ]
                if not pending:
                    return []
                for migration in pending:
                    logger.info(
                        "Applying migration %s: %s",
                        migration.version,
                        migration.description,
                    )
                    migration.upgrade(conn)
                    conn.execute(
                        """
                        INSERT INTO schema_migrations
                            (version, description, applied_at)
                        VALUES (?, ?, ?)
                        """,
                        (
                            migration.version,
                            migration.description,
                            datetime.now(timezone.utc).isoformat(
                                timespec="seconds"
                            ),
                        ),
                    )
                    applied_now.append(migration.version)
        except MigrationError:
            raise
        except Exception as exc:
            raise MigrationError(
                "Applying migrations failed; the pending migration batch was "
                "rolled back and no schema changes were saved. Fix the reported "
                f"error and retry: {exc}"
            ) from exc
    return applied_now


def rollback_to(target, target_version="base"):
    """Roll back applied migrations newer than ``target_version``.

    ``target_version`` is the version that should remain applied. Use
    ``"base"`` (the default) to roll back every applied migration. Rollback is
    destructive for data stored in tables created by the rolled-back
    migrations; back up the database first. The whole rollback batch is
    transactional and returns the versions removed.
    """
    if target_version in (None, "", "base"):
        cutoff_index = -1
    else:
        cutoff_index = _migration_index(target_version)
        if cutoff_index is None:
            raise MigrationError(
                f"Unknown rollback target: {target_version}"
            )

    rolled_back = []
    with _connection_scope(target) as conn:
        batch_name = "migration_rollback_batch"
        try:
            with _savepoint(conn, batch_name):
                if not _table_exists(conn, "schema_migrations"):
                    return []
                applied = _applied_versions(conn)
                for index in range(len(MIGRATIONS) - 1, -1, -1):
                    migration = MIGRATIONS[index]
                    if index <= cutoff_index:
                        continue
                    if migration.version not in applied:
                        continue
                    logger.info(
                        "Rolling back migration %s: %s",
                        migration.version,
                        migration.description,
                    )
                    migration.downgrade(conn)
                    conn.execute(
                        "DELETE FROM schema_migrations WHERE version = ?",
                        (migration.version,),
                    )
                    rolled_back.append(migration.version)
        except MigrationError:
            raise
        except Exception as exc:
            raise MigrationError(
                "Rolling back migrations failed; the rollback batch was "
                "undone. Restore the latest backup if the database still "
                f"cannot be opened normally: {exc}"
            ) from exc
    return rolled_back


def rollback_migration(target, version):
    """Roll back a single applied migration if it is the newest applied one."""
    with _connection_scope(target) as conn:
        if not _table_exists(conn, "schema_migrations"):
            raise MigrationError(f"Migration is not applied: {version}")
        applied = _applied_versions(conn)
    if version not in applied:
        raise MigrationError(f"Migration is not applied: {version}")
    index = _migration_index(version)
    if index is None:
        raise MigrationError(f"Unknown migration version: {version}")
    newer_applied = [
        migration.version
        for migration in MIGRATIONS[index + 1 :]
        if migration.version in applied
    ]
    if newer_applied:
        raise MigrationError(
            f"Roll back newer migration(s) first: {', '.join(newer_applied)}"
        )
    previous = MIGRATIONS[index - 1].version if index > 0 else "base"
    return rollback_to(target, previous)


def migration_status(target) -> list[dict]:
    """Return every known migration with its applied state."""
    with _connection_scope(target) as conn:
        applied_rows = {
            row["version"]: row for row in _applied_rows(conn)
        }
    return [
        {
            "version": migration.version,
            "description": migration.description,
            "applied": migration.version in applied_rows,
            "applied_at": (
                applied_rows[migration.version]["applied_at"]
                if migration.version in applied_rows
                else None
            ),
        }
        for migration in MIGRATIONS
    ]


def format_migration_status(target) -> str:
    lines = []
    for item in migration_status(target):
        state = "applied" if item["applied"] else "pending"
        suffix = f" at {item['applied_at']}" if item["applied_at"] else ""
        lines.append(
            f"{item['version']}  {state}{suffix}  {item['description']}"
        )
    return "\n".join(lines)
