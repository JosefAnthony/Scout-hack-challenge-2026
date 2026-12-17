"""Command-line runner for Scout campaign management migrations."""

import argparse
import sys

from database.db import get_db_path
from migrations.runner import (
    MigrationError,
    apply_migrations,
    format_migration_status,
    rollback_to,
)


def _build_parser():
    parser = argparse.ArgumentParser(
        prog="python -m migrations",
        description=(
            "Apply, inspect, and roll back Scout campaign management "
            "database migrations."
        ),
    )
    parser.add_argument(
        "--db",
        dest="db_path",
        default=None,
        help="SQLite database path (defaults to SCOUT_DB_PATH or data/tasks.db).",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("status", help="Show applied and pending migrations.")

    upgrade = subparsers.add_parser(
        "upgrade",
        help="Apply pending migrations, optionally up to a target version.",
    )
    upgrade.add_argument(
        "target",
        nargs="?",
        default=None,
        help="Optional migration version to stop after.",
    )

    rollback = subparsers.add_parser(
        "rollback",
        help=(
            "Roll back migrations newer than --to. The default target 'base' "
            "rolls back every applied migration and is destructive."
        ),
    )
    rollback.add_argument(
        "--to",
        dest="target",
        default="base",
        help="Version that should remain applied, or 'base' (default).",
    )
    return parser


def main(argv=None):
    parser = _build_parser()
    args = parser.parse_args(argv)
    db_path = args.db_path or get_db_path()

    try:
        if args.command == "status":
            print(format_migration_status(db_path))
            return 0
        if args.command == "upgrade":
            applied = apply_migrations(db_path, args.target)
            if applied:
                print("Applied migrations:")
                for version in applied:
                    print(f"  {version}")
            else:
                print("Database is already up to date.")
            return 0
        if args.command == "rollback":
            rolled_back = rollback_to(db_path, args.target)
            if rolled_back:
                print("Rolled back migrations:")
                for version in rolled_back:
                    print(f"  {version}")
            else:
                print("No applied migrations needed rolling back.")
            return 0
    except MigrationError as exc:
        print(f"Migration error: {exc}", file=sys.stderr)
        return 1
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
