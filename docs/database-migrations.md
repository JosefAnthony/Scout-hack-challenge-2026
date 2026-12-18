# Database migrations

Scout tracks campaign schema versions in the `schema_migrations` SQLite table,
which records each applied version, its description, and its UTC application
time. Migration scripts live in `migrations/versions/` and expose `VERSION`,
`DESCRIPTION`, `upgrade(conn)`, and `downgrade(conn)`. The runner in
`migrations/runner.py` discovers scripts in filename order and applies pending
versions automatically whenever `database.db.ensure_schema()` initializes a
database.

## Campaign management migrations

| Version | Creates or upgrades |
| --- | --- |
| `001_campaign_management_tables` | `campaigns` (including legacy column upgrades) and `campaign_task_types` |
| `002_campaign_publication_history` | `campaign_publication_history` and its campaign index |
| `003_campaign_analytics_daily` | `campaign_analytics_daily` and its retention index |

## Inspect and apply

Commands use `SCOUT_DB_PATH` when set, otherwise `data/tasks.db`. Pass
`--db PATH` to target a different SQLite file.

```powershell
python -m migrations status
python -m migrations upgrade
python -m migrations upgrade 002_campaign_publication_history
```

`status` lists applied and pending versions. `upgrade` applies pending
migrations in a transactional savepoint; an optional target version stops
after that version. Applying an already current database, or rerunning after a
failure, is safe and idempotent. A failed batch is rolled back and the command
exits nonzero without recording partial versions.

Legacy databases created before migration tracking existed are adopted
automatically: `upgrade` (or `ensure_schema()`) keeps existing campaign rows and
task-type assignments, adds missing campaign columns with their historical
defaults, creates any missing campaign tables and indexes, and records all
versions in `schema_migrations`. If an incompatible legacy `campaigns` table is
missing required base columns, the upgrade fails safely without changing the
schema.

## Back up before rollback

Rollback is destructive. Downgrading removes the tables, indexes, and any data
created by the rolled-back migrations:

- `003_campaign_analytics_daily` drops daily analytics aggregates.
- `002_campaign_publication_history` drops publication audit history.
- `001_campaign_management_tables` drops campaign definitions and task-type
  assignments.

Always make a backup copy first, with the application stopped if possible:

```powershell
Copy-Item data\tasks.db data\tasks.db.backup
python -m migrations rollback --to 002_campaign_publication_history
```

On macOS/Linux use `cp data/tasks.db data/tasks.db.backup`.

`--to` names the version that should remain applied; `--to base` (the default)
rolls back every applied migration. Rollback runs newest-to-oldest in one
transactional savepoint. If any downgrade fails, the whole rollback batch is
undone and the command exits nonzero; fix the reported error and retry, or
restore the backup if the database cannot be opened normally. After a rollback,
run `python -m migrations upgrade` to reapply pending migrations.

## Recovering from a failed migration

1. Read the `Migration error` message; it reports the failed version and
   reason.
2. Fix the cause (for example, a permissions problem or an incompatible legacy
   schema), or restore the latest backup.
3. Rerun `python -m migrations upgrade`. The failed batch was rolled back and no
   partial migration was recorded, so a clean retry is safe.
4. Verify the result with `python -m migrations status`.

Do not edit migration scripts that have already been applied. Add a new
numbered script under `migrations/versions/` that implements `upgrade(conn)` and
`downgrade(conn)` and declares `VERSION` and `DESCRIPTION`.

## Test on a disposable database

Use a temporary path rather than `data/tasks.db`:

```powershell
python -m migrations --db $env:TEMP\scout-migration-test.db upgrade
python -m migrations --db $env:TEMP\scout-migration-test.db status
python -m migrations --db $env:TEMP\scout-migration-test.db rollback --to base
Remove-Item $env:TEMP\scout-migration-test.db
```

The automated coverage lives in `tests/test_campaign_migrations.py` and runs
against pytest temporary directories, not the real local database.
