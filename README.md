# Scout

Scout helps editors find missing Wikidata information and turn it into small editing tasks.

## Quick start

### Windows PowerShell

```powershell
cd path\to\Scout-hack-challenge-2026
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt -r requirements-dev.txt
python -m database.init_db
python app.py
```

### macOS/Linux

```bash
cd path/to/Scout-hack-challenge-2026
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
python -m database.init_db
python app.py
```

`database.init_db` creates the schema and imports the published campaign
definitions from `data/seed_campaigns.json`. To import any missing seed
campaigns later, run `python -m database.seed_campaigns`; existing campaign
settings and task-type assignments are preserved so maintainer edits are not
overwritten.

Campaign schema changes are managed by versioned migrations in
`migrations/versions/` and tracked in `schema_migrations`. Running
`python -m database.init_db` or `ensure_schema()` applies pending migrations
automatically. Run `python -m migrations status` to inspect them or
`python -m migrations upgrade` to apply them directly. See
[Database migrations](docs/database-migrations.md) for backup, rollback, and
safe recovery guidance, and [Campaign database schema](docs/campaign-database-schema.md)
for the reviewed tables, indexes, audit fields, and lifecycle rules.

Open <http://127.0.0.1:5000> in your browser.

The current homepage searches for **Nigerian musicians missing dates of birth**. Scout queries Wikidata directly when you click **Find tasks** and caches successful direct results for 15 minutes by default. Set `SCOUT_SEARCH_TTL` to change this lifetime in seconds; failed queries do not replace saved results.
The task finder can also filter by Beginner, Intermediate, or Difficult; the
Difficult label maps to the existing `general` difficulty metadata. Results
can be sorted by task title, difficulty, or freshness; missing sort metadata
appears last, with task IDs providing a deterministic tie-breaker.
Selecting a task title opens a detail page with its Wikidata item, missing
property, editing guidance, and a direct link to edit the item on Wikidata.
Country selection includes Africa and any other continent with cached country
membership. The background country refresh caches Wikidata continent (P30)
membership; region searches use at most 100 cached member countries per query.
Africa remains available from the bundled country list and keeps its existing
continent query. Use `resolve_region()` and `get_region_countries()` in
`services/country_service.py` to resolve regions and retrieve bounded cached
membership.
Topic labels, descriptions, and entity-type metadata are defined in the
property catalog and exposed at `GET /api/tasks/topics`. The task finder
selector and its topic help text use the same catalog metadata. Topics are
configured as `TopicDef` entries without query-builder branches; the catalog
currently includes musicians, writers, politicians, actors, scientists, women
scientists, footballers, and journalists (Q1930187).
Missing-property tasks are defined in `services/property_catalog.py` through
`PropertyDef` and `GenerationRule`. The catalog drives WDQS query generation,
wbgetentities validation, task copy, selectors, discovery combos, and campaign
task choices. It currently includes date of birth (P569), genre (P136), English
description, references (P27), official website (P856), and place of birth
(P19). A property is shown to users only when its generation rule is
implemented.
Task dictionaries are validated by `services/task_schema.py` before cache
writes, after cache reads, and before finder or preview results reach templates.
Required fields are `qid`, `label`, `country`, `topic`, `taskType`, `message`,
`action`, `property`, `wikidataUrl`, and `difficulty`; `hint`, `fetchedAt`,
`language`, and the single-value `genre` edit field are optional. Malformed
tasks raise `TaskSchemaError` naming the task and every missing or invalid
field. Description tasks carry the exact target `language` code from the
property catalog (for example `en`); cached tasks persist that metadata in the
`tasks.language` column.
Inline task editing on the task finder and task detail page uses the shared
task-type editor registry in `static/task-editor.js`. The `missing_description`
form displays the target language from task metadata, explains when it differs
from the English Scout interface, and submits the description with that exact
language code. For `missing_genre`, the MVP form accepts one genre value per
save as a scalar `genre` string; see
[Missing-genre inline editor](docs/missing-genre-editor.md) for the decision,
rationale, and payload contract.
Inline editing records privacy-safe funnel analytics through
`POST /api/tasks/editor-events` using only an allowlisted event name and task
type; no form values, usernames, or per-user records are collected. See
[Inline edit funnel analytics](docs/edit-funnel-analytics.md) for the event
schema, privacy guarantees, recorder API, and storage layout.
Inline edit writes are sent to `POST /api/tasks/edits` with a session-bound
CSRF token in the `X-CSRF-Token` header. The Flask-free edit service module in
`services/edit_service.py` defines typed request models for all six supported
task types, structured result/error response models, validation and canonical
payload building, the `TaskEditService` interface
(`apply_inline_edit(edit, expected_label=None)`), execution helpers, and
`FakeTaskEditService`. `services/task_edit_service.py` re-exports that API and
wires the production `DatabaseTaskEditService` to the task cache; request
session and feature-flag checks live in `services/edit_request_security.py`.
Tests can inject `FakeTaskEditService` through `set_task_edit_service()` or the
Flask `TASK_EDIT_SERVICE` config value. Edit requests validate canonical
Wikidata item IDs, catalog-recognized task types, and optional requested
`topic`/`property` metadata against the property catalog's applicability rules
before invoking the edit service or any Wikidata API. Reference editor values
are mapped to Wikibase reference snaks by `services/reference_mapping.py`:
reference URLs use P854 string values, optional source titles use P1476
monolingual text, and optional retrieval dates use P813 Wikibase time values
with year/month/day precision. Set
`SCOUT_INLINE_EDITING_ENABLED=0` to hide edit actions and reject edit writes, or
`SCOUT_READ_ONLY=1` to put Scout in read-only mode and reject inline edit
writes. Repeated Save submissions are guarded on the client so only one edit
request is sent.
Discovery worker cycles record structured metrics in the `discovery_metrics`
SQLite table and as `discovery_cycle_metrics {...}` JSON log lines. Each cycle
records `mode`, `started_at`, `finished_at`, `duration_ms`, `query_count`,
`query_duration_ms`, `successes`, `failures`, `queued_requests`,
`queued_requests_remaining`, and `tasks_saved`. Only allowlisted numeric and
timestamp fields are stored, so credentials, tokens, query text, and request
payloads are never written to metrics. Inspect recent cycles locally without a
third-party service:

```bash
python discover_tasks.py --show-metrics
```

Use `--metrics-limit N` to change the number of recent cycles printed.
Broad discovery requests are bounded by two configurable sampling controls:
`--worldwide-sample-size` / `SCOUT_WORLDWIDE_SAMPLE_SIZE` (default 10) caps
concrete combos sampled for all-countries requests, while
`--concrete-combo-budget` / `SCOUT_CONCRETE_COMBO_BUDGET` (default 20) caps
concrete combos expanded from any broad request. Sampling rotates fairly using a
persisted window in `discovery_sampling` without resetting per-combo cursors or
refresh timestamps, and worker query caps and request priority ordering remain
enforced.
Run read-only SQLite integrity and task-pool foreign-key checks at any time:

```bash
python discover_tasks.py --check-integrity
```

The command opens `SCOUT_DB_PATH` with SQLite `mode=ro` (never creating schema
or writing/migrating the database), runs `PRAGMA integrity_check`,
`PRAGMA foreign_key_check`, and verifies that `combo_tasks` rows reference
existing `tasks`. It prints a structured JSON report containing `database_path`,
`ok`, violation details, and errors, and exits nonzero on failure.
Campaign definitions support optional `start_date` and `end_date` values in
`YYYY-MM-DD` format. Dates are compared using the UTC calendar, and an end
date is inclusive. Campaigns outside their date range are labeled as upcoming
or expired on the campaigns page; blank dates leave existing campaigns active.

## Run tests

With the virtual environment activated:

```bash
python -m pytest
```

The tests use mocked Wikidata responses and do not require network access.

### Browser end-to-end smoke test

`tests/test_browser_smoke.py` starts the Flask application against a temporary
SQLite database and drives the task finder in headless Chromium with Playwright.
The finder API is served by an in-test mock endpoint, so the test does not call
live Wikidata or require network access. It covers app startup, finder
submission, the loading state, successful results, and the fallback shown when
WDQS is unavailable.

Install the development requirements and a Playwright browser once:

```bash
pip install -r requirements-dev.txt
python -m playwright install chromium
```

On Linux, `python -m playwright install --with-deps chromium` also installs
required system libraries. If Playwright's Chromium is missing, the test falls
back to an installed Google Chrome or Microsoft Edge; if no compatible browser
is available it skips with installation instructions. Run it directly with:

```bash
python -m pytest tests/test_browser_smoke.py
```

### Local mock Wikidata service

`tests/mock_wikidata.py` provides a test-only local HTTP service for offline
integration flows. It serves deterministic fixtures from
`tests/fixtures/mock_wikidata.json`:

- `GET /sparql?query=...` returns WDQS `results.bindings` fixtures.
- `GET /w/api.php?action=wbgetentities&ids=...` returns deterministic entities
  with labels, descriptions, and claims; unknown QIDs are marked missing.

The service uses only the Python standard library and development requirements.
`utils/fetcher.py` and `utils/wikidata_api.py` honor `SCOUT_WDQS_URL` and
`SCOUT_WIKIDATA_API_URL`; when unset, the production Wikidata endpoints remain
the defaults. The focused mock tests start the service on an ephemeral localhost
port, point both variables at it, and install a requests guard that rejects
non-localhost URLs, proving mock mode never contacts the network.

Run the focused verification command:

```bash
python -m pytest tests/test_mock_wikidata.py tests/test_fetcher.py tests/test_wikidata_api.py
```

To run the mock service manually for local integration work:

```bash
python tests/mock_wikidata.py --port 8765
```

Then point Scout at the local service, for example in PowerShell:

```powershell
$env:SCOUT_WDQS_URL="http://127.0.0.1:8765/sparql"
$env:SCOUT_WIKIDATA_API_URL="http://127.0.0.1:8765/w/api.php"
```

## Static type checking

With the development requirements installed, run:

```bash
python -m mypy
```

The configured scope covers the task API and task-detail route/service
boundaries listed in `mypy.ini`. Imported dependencies are followed silently
and missing import stubs are ignored, so third-party packages do not need to
be typed as part of this check.

## Optional Wikimedia login

Browsing works without login. To enable Wikimedia OAuth locally, set:

```powershell
$env:SECRET_KEY="replace-with-a-random-secret"
$env:WIKIMEDIA_CLIENT_SECRET="your-client-secret"
$env:WIKIMEDIA_REDIRECT_URI="your-registered-callback-url"
```

The OAuth callback must be registered with Wikimedia. Never commit the client secret.

To allow specific Wikimedia usernames to manage campaign settings and visibility, configure
the comma-separated `CAMPAIGN_MAINTAINERS` environment variable. Access is
denied when it is unset:

```powershell
$env:CAMPAIGN_MAINTAINERS="EditorOne,Editor Two"
```

The read-only public campaign directory is available at `/campaigns`. It reads
published campaign definitions from Scout's database and loads task results
from the local cache; browsing the directory does not query Wikidata directly.
The directory can be filtered by catalog topic and campaign geographic scope;
the validated selections are stored in the URL query string for sharing.

Maintainers must also sign in through Wikimedia OAuth. The management page is
available at `/campaigns/manage`, where they can edit campaigns and manage
publication status. Maintainers can create campaigns as private drafts from
the dashboard; drafts remain absent from public listings until published.
Campaigns can use an optional direct HTTPS JPG, PNG, or WebP banner hosted on
`upload.wikimedia.org`; other hosts and formats are rejected. The recommended
banner dimensions are 1200 x 400 pixels (3:1). Missing or failed images show
Scout's built-in fallback artwork.
The **Preview appearance** action shows a private,
non-indexed rendering of a saved campaign; the edit form can preview unsaved
changes in a separate tab before saving or publishing. The create and edit forms
also offer **Preview matching tasks**, a read-only sample of up to five open
tasks drawn through the same bounded task search used by the task finder, with
clear empty and unavailable states.
See [Campaign management permissions](docs/campaign-permissions.md) for the
permission matrix, role assignment, and authorization checks, and
[Campaign lifecycle](docs/campaign-lifecycle.md) for state definitions,
transition rules, and the review-state decision. Archive is specified as a
future maintainer-only state but is not implemented; delete is out of scope.
The campaign analytics dashboard and CSV export are maintainer-only; see
[Campaign analytics export](docs/campaign-analytics-export.md) for metric
definitions, privacy exclusions, and retention. The public campaign listing
also shows a signed-in editor's own recent opened and contribution-matched
completed task counts; anonymous browsing remains available without personal
activity requests.
The signed-in contributions page paginates Wikidata's user-contribution
history while retaining its filter to items opened from Scout. Page links use
short-lived signed continuation cursors; expired cursors safely restart at the
latest edits.

## If tasks do not load

1. Confirm the app is running from this repository directory.
2. Check that port `5000` is not being used by another Scout process.
3. Try the API directly: <http://127.0.0.1:5000/api/tasks/countries>
4. Check the terminal for Wikidata Query Service errors.

## Main files

- `app.py` — starts the Flask application.
- `templates/index.html` — finder page.
- `routes/campaign_management.py` — maintainer-only campaign management blueprint.
- `services/campaign_lifecycle.py` — canonical campaign states and transition rules.
- `routes/tasks.py` — task API.
- `data/seed_campaigns.json` — published campaign definitions.
- `database/seed_campaigns.py` — repeatable campaign database import.
- `migrations/` — versioned campaign schema migrations, runner, and rollback CLI.
- `services/property_catalog.py` — topics and missing-property definitions.
- `services/sparql_builder.py` — Wikidata queries.
- `tests/mock_wikidata.py` — deterministic offline WDQS/wbgetentities mock service.
- `data/tasks.db` — local SQLite database.
