# Scout

Scout helps editors find missing Wikidata information and turn it into small editing tasks.

## User guide

For instructions on using Scout—including the country, topic, and missing-property
filters, task cards, pagination, and the Wikidata editing workflow—see the
[Scout User Guide](https://meta.wikimedia.org/wiki/Scout:_A_User_Guide_to_Finding_and_Completing_Wikidata_Tasks).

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
definitions from `data/seed_campaigns.json`. To repeat the campaign import
later, run `python -m database.seed_campaigns`; rerunning it updates the same
campaign IDs and task-type assignments without adding duplicates.

Campaign schema changes are managed by versioned migrations in
`migrations/versions/` and tracked in `schema_migrations`. Running
`python -m database.init_db` or `ensure_schema()` applies pending migrations
automatically. Run `python -m migrations status` to inspect them or
`python -m migrations upgrade` to apply them directly. See
[Database migrations](docs/database-migrations.md) for backup, rollback, and
safe recovery guidance.

Open <http://127.0.0.1:5000> in your browser.

The current homepage searches for **Nigerian musicians missing dates of birth**. Scout queries Wikidata directly when you click **Find tasks** and caches successful direct results for 15 minutes by default. Set `SCOUT_SEARCH_TTL` to change this lifetime in seconds; failed queries leave existing cached results untouched. Set `SCOUT_QUERY_LIMIT` to change the WDQS batch size; values are clamped to a safe maximum and invalid values fall back to the default of 20.

Selecting a task title opens a task detail page with the Wikidata item, the
missing property, editing guidance, and a direct link to edit the item on
Wikidata.

The country selector also accepts continents. The scheduled country refresh
caches Wikidata continent (P30) membership, so the finder can search cached
regions such as Asia, Europe, North America, South America, Oceania, and
Antarctica. Africa remains available from the bundled country list even before
the first refresh. Region searches are capped at 100 cached member countries;
a region with more cached members is rejected rather than building an
unbounded query. `resolve_region()` and `get_region_countries()` in
`services/country_service.py` expose the same cache to other callers.

Missing-property tasks are defined in `services/property_catalog.py` through
`PropertyDef` and `GenerationRule`. The catalog drives WDQS query generation,
wbgetentities validation, task copy, selectors, discovery combos, and campaign
task choices. It currently includes date of birth (P569), genre (P136), English
description, references (P27), official website (P856), and place of birth
(P19). A property is shown to users only when its generation rule is
implemented.
Background discovery expands broad filter requests into concrete
country/topic/property queries. Two validated controls bound that fan-out:
`--worldwide-sample-size` / `SCOUT_WORLDWIDE_SAMPLE_SIZE` (default 10) caps the
all-countries sample, and `--concrete-combo-budget` /
`SCOUT_CONCRETE_COMBO_BUDGET` (default 20) caps any broad request. Sampling
rotates fairly using a persisted `discovery_sampling` offset without resetting
per-combo cursors or refresh timestamps, and queued user requests keep priority
over deferred broad expansions.

Description tasks carry the exact target `language` code from the property
catalog (for example `en`); cached tasks persist that metadata in the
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
CSRF token in the `X-CSRF-Token` header. Set `SCOUT_INLINE_EDITING_ENABLED=0`
to hide edit actions and reject edit writes, or `SCOUT_READ_ONLY=1` to put
Scout in read-only mode and reject inline edit writes. Repeated Save
submissions are guarded on the client so only one edit request is sent.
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

With the virtual environment activated, install the Chromium browser used by the
accessibility regression tests:

```bash
python -m playwright install chromium
```

Then run the complete test suite, including accessibility regression tests:

```bash
python -m pytest
```

The tests use mocked Wikidata responses and do not require network access.
Fetcher and discovery tests load deterministic WDQS responses from
`tests/fixtures/wdqs/`; see its README for the fixture format and refresh
steps. The accessibility tests in `tests/test_accessibility.py` use Playwright
to check form labels, focusable controls, status regions, accessible link
names, and keyboard-reachable task results on the homepage.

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

## Coverage reporting

Create and activate the virtual environment from the repository root, then
install the runtime and development requirements:

```bash
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
```

On Windows PowerShell, activate the environment with:

```powershell
.\venv\Scripts\Activate.ps1
```

Run the focused fetcher and discovery tests with coverage:

```bash
python -m pytest tests/test_fetcher.py tests/test_discover_tasks.py
```

Run the complete suite and publish the terminal coverage summary with:

```bash
python -m pytest
```

`pytest.ini` enables `pytest-cov` for every pytest run and requests a
`term-missing` report, so each application module appears in a readable table
with uncovered line numbers. `.coveragerc` measures application Python modules
and omits `venv`, tests, caches, fixture/benchmark data, and generated output
such as `htmlcov` and `coverage.xml`.

The configured `fail_under = 1` establishes a non-zero coverage baseline: a run
that collects no application coverage fails instead of silently reporting
success.

## Static type checking

With the development requirements installed, run:

```bash
python -m mypy
```

The configured scope covers the task API and task-detail route/service
boundaries listed in `mypy.ini` (`routes/tasks.py`, `routes/task_detail.py`,
`services/task_types.py`, and `services/task_details.py`). Imported modules are
followed silently and missing import stubs are ignored, so third-party packages
do not need to be typed as part of this check. `check_untyped_defs` and
`disallow_incomplete_defs` guard the typed scope from regressing.

## Run query benchmarks

The local SPARQL query-generation benchmarks use fixed cases stored in
`tests/fixtures/query_benchmarks.json`. They cover a musician query, a
footballer query, a broad-topic query and a missing-property query.

The benchmarks do not send requests to Wikidata or depend on WDQS availability.

Run from the repository root:

```bash
python tests/benchmark_sparql_queries.py
```

The runner performs 10 warm-up iterations and 100 measured iterations per
case by default. It reports median, minimum and maximum query-generation
time, together with query size in characters and bytes.

To change the number of measured iterations:

```bash
python tests/benchmark_sparql_queries.py --iterations 200 --warmup 20
```

### Interpreting results

Use the median as the main performance indicator. Minimum and maximum
measurements show variation between runs.

As an initial local baseline, aim for a median query-generation time
below 10 ms per case. This is a development guideline, not a CI
pass/fail threshold, because results vary with hardware and system load.

Compare results on the same machine and Python environment when checking
whether a code change has affected performance.

## Release smoke check

Before a release, run the smoke check against a clean temporary database:

```bash
python tests/release_smoke.py
```

The command creates a throwaway SQLite database, initializes the schema,
renders the home page, lists countries, and requests one task with mocked
Wikidata responses. It never touches `data/tasks.db` or makes live network
requests, and it exits with a non-zero status if any check fails.

## Development checks

Install the development dependencies:

```bash
python -m pip install -r requirements.txt -r requirements-dev.txt
```

Install the pre-commit hook:

```bash
pre-commit install
```

The checks include Ruff linting, formatting verification, Python syntax checks, and the test suite. The Ruff checks use check-only mode and do not rewrite files or modify generated data.

## SPARQL diagnostic preview

Signed-in users can preview the SPARQL generated from validated filters without executing the query.

Example:

"/api/tasks/query-preview?country=nigeria&topic=musicians&type=missing_birthdate"

Optional parameters:

- "limit": Number of results to include (1–20).
- "offset": Number of results to skip (0 or greater).

The endpoint returns a JSON response containing "diagnostic: true", a message confirming that the query has not been executed, and the generated SPARQL query. Invalid filters are rejected with an error response.

## Optional Wikimedia login

Browsing works without login. To enable Wikimedia OAuth locally, set:

```powershell
$env:SECRET_KEY="replace-with-a-random-secret"
$env:WIKIMEDIA_CLIENT_SECRET="your-client-secret"
$env:WIKIMEDIA_REDIRECT_URI="your-registered-callback-url"
```

The OAuth callback must be registered with Wikimedia. Never commit the client secret.

The WDQS query timeout can be configured with `SCOUT_WDQS_TIMEOUT_SECONDS` (default: 20 seconds). Invalid values fall back to the default.

## Interface languages

The language selector in the header lists every language that has a file in
`translations/`. The choice is remembered in a `scout_lang` cookie. Without
one, Scout uses the browser's preferred language, and `?uselang=fr` previews a
language for a single page view. Unsupported languages fall back to English, and
so do messages missing from a translation.

To add a language, copy `translations/en.json` to `translations/<code>.json`.
Set `@metadata.name` to the language's own name (for example `Hausa`) and
`@metadata.dir` to `ltr` or `rtl`, then translate the values. `qqq.json`
explains what each message is for.

Translation files are JSON objects named after their language code:

- `en.json` is the default catalog and must contain every message.
- Other languages use the same keys with translated values.
- `qqq.json` documents each message for translators and is never offered
  as an interface language.

To add a language:

1. Copy `translations/en.json` to `translations/<code>.json`.
2. Set `@metadata.name` to the language's own name and `@metadata.dir`
   to `ltr` or `rtl`.
3. Translate the values, keeping the keys unchanged.
4. Keep placeholders such as `$1` and `$2`; Scout replaces them with
   dynamic values.
5. Make sure every message in `en.json` has an entry. The tests fail if a
   shipped translation is incomplete.

Adding a language does not require new page templates: finder labels,
loading text, empty and error states, sign-in notices, account links,
pagination and task-card guidance all come from the catalog.

## Label languages

Task cards show each Wikidata item's label in the interface language. The task
API takes `?lang=<code>`, for example `/api/tasks/?country=Q1033&topic=writers&type=missing_birthdate&lang=yo`.
Only codes listed in `LABEL_LANGUAGES` in `services/property_catalog.py` are
accepted; any other value uses the server default. That default is English
unless `SCOUT_LABEL_LANGUAGE` is set to a listed code.

A label is looked up in a fixed order: the selected language, then Wikidata's
language-neutral `mul` label, then English, then the stored label, then the
QID. Each task reports where its label came from in `labelLanguage`. When a
card shows another language's label, a small badge such as `EN` marks it, a
hint that the item still needs a label in your language.

## Description languages

The "missing description" task looks for a description in the same language,
so a Yoruba visitor gets items that have no Yoruba description, even when they
already have an English one. The SPARQL filter (`FILTER(LANG(?itemDescription) = "yo")`)
and the Wikidata API check both take the validated `?lang=` value, so they
always agree. Each task reports the language in `gapLanguage` (`null` for gaps
that do not depend on a language). Cards show it after the property, for
example "Description · Yoruba", and open Wikidata with `uselang` set to that
language so its description box comes first.

The shared task pool is discovered in English (`POOL_LANGUAGE`). When the pool
is used for another language, its tasks are checked again in that language.
Items that already have a description there are hidden, but they stay open in
the pool for English.

A rule can be pinned to one language with `GenerationRule(language="fr")`.
That language must be listed in `LABEL_LANGUAGES`.

## API reference

Scout exposes task and campaign data under `/api/tasks`. The examples below
use a locally running Scout instance at `http://127.0.0.1:5000`.

### List tasks

```text
GET /api/tasks/?country=Q1033&topic=writers&type=missing_birthdate&limit=10
```

The trailing slash is optional. Supported query parameters are:

| Parameter | Description | Default |
| --- | --- | --- |
| `country` | Country name or Wikidata QID, or a cached region such as `africa` or `asia`. Use `all` for all countries. | `all` |
| `topic` | Topic filter, or `all`. | `all` |
| `type` | Missing-property task type, or `any`. | `any` |
| `difficulty` | Optional difficulty: `beginner`, `intermediate`, or `general`. | No filter |
| `sort` | Optional ordering: `title` (A–Z), `difficulty` (easiest first), or `freshness` (newest first). | Default order |
| `lang` | Preferred task-label language when supported by Scout. | Server default |
| `limit` | Number of results, from 1 through 20. | `20` |
| `cursor` | Non-negative pagination cursor returned as `nextCursor` by the previous page. | No cursor |
| `live` | `1` or `true` changes fallback cache-status handling. | `0` |
| `meta` | Accepted as a compatibility flag; it does not currently change the response. | `0` |

Successful responses are JSON objects. `sort` orders the whole filtered pool
before pagination: difficulty ranks `beginner`, `intermediate`, then `general`,
freshness uses the most recent check first, and tasks with missing sort metadata
sort last. QID and task order provide deterministic tie-breaks. This is an
illustrative response shape; task availability depends on Wikidata and the local
cache:

```json
{
  "tasks": [
    {
      "qid": "Q12345",
      "label": "Example item",
      "labelLanguage": "en",
      "country": "Nigeria",
      "topic": "writers",
      "taskType": "missing_birthdate"
    }
  ],
  "fallback": {
    "labelHydrationFallback": false,
    "gapValidationFallback": false
  },
  "total": 1,
  "limit": 10,
  "labelLanguage": "en",
  "cursor": null,
  "nextCursor": null,
  "capped": false,
  "sampled": false,
  "discovering": false
}
```

`tasks` contains the matching task cards. `total` is the count known for the
current result or cache pool; `nextCursor` is `null` when there is no next
page. `discovering` indicates that Scout is populating or recovering the
cache. Responses may include the `X-Scout-Cache` header with `hit`, `miss`, or
`queued`.

`fallback` reports whether validation failed open without exposing exception
details: `labelHydrationFallback` is true when labels could not be refreshed
and stored labels or QIDs were kept, and `gapValidationFallback` is true when
gap validation could not reach Wikidata and tasks were kept. Campaign task
responses include the same `fallback` object. Server logs record the failure
class, such as `gap_validation_failed_open exception_type=...`.

Invalid selections return HTTP 400 with JSON such as:

```json
{"error": "Unknown difficulty: 'expert'. Supported: beginner, general, intermediate"}
```

Unexpected task-generation failures return HTTP 500:

```json
{"error": "Failed to fetch tasks"}
```

### List campaigns

```text
GET /api/tasks/campaigns
```

Campaigns are returned as a JSON array. Optional filters are:

| Parameter | Description |
| --- | --- |
| `status` | `draft`, `published`, `unpublished`, or `archived`. Unsupported values are ignored. |
| `search` | Case-insensitive text matched against the campaign name and description. |

For example:

```text
GET /api/tasks/campaigns?status=published&search=writers
```

An illustrative response is:

```json
[
  {
    "id": "example-campaign",
    "name": "Example campaign",
    "description": "An example campaign description.",
    "country": "Nigeria",
    "geographic_scope": "Nigeria",
    "topic": "writers",
    "status": "published",
    "task_types": ["missing_birthdate"]
  }
]
```

Only published campaigns are returned by the public endpoint. If the campaign
database is empty, Scout imports the bundled seed definitions before reading
it. The campaign list is generated from the local database and does not query
Wikidata.

### Run a campaign

```text
GET /api/tasks/campaign/<campaign_id>
```

This endpoint loads cached tasks for the selected published campaign using its
stored country, topic, and task types. For example:

```bash
curl "http://127.0.0.1:5000/api/tasks/campaign/nigerian_musicians?limit=10"
```

Supported query parameters are `limit` (from 1 through 20) and `cursor` (a
non-negative task-pool cursor). A successful response has this shape:

```json
{
  "tasks": [],
  "nextCursor": null,
  "hasMore": false,
  "discovering": true
}
```

When the first page is empty, Scout queues background discovery and returns
HTTP 200 with an empty `tasks` array and `discovering: true`. This is an
unavailable-yet state, not a request failure. Use `nextCursor` from a response
to request the following page until `hasMore` is false.

Campaign task errors are JSON objects with an `error` field:

| HTTP status | Meaning |
| --- | --- |
| `400` | Invalid cursor or limit. |
| `404` | The campaign does not exist or is not publicly available. |
| `500` | The campaign country could not be resolved or task loading failed. |

### Reproduce the examples locally

Start Scout using the [Quick start](#quick-start) instructions, then run:

```bash
curl "http://127.0.0.1:5000/api/tasks/campaigns"
curl "http://127.0.0.1:5000/api/tasks/campaigns?status=published&search=writers"
curl "http://127.0.0.1:5000/api/tasks/?country=Q1033&topic=writers&type=missing_birthdate&limit=10"
```

The test suite uses mocked Wikidata responses and does not require live WDQS
access:

```bash
python -m pytest
```

## Property applicability

Scout uses topics, entity types, and property applicability to determine which
missing-information tasks can be offered to contributors.

### Topics and entity types

A topic represents a subject area that Scout searches for, such as musicians,
writers, politicians, actors, and footballers. An entity type describes the
kind of Wikidata item associated with a topic. The current configuration uses
the `person` entity type, representing a human being (`Q5`).

Each topic definition specifies its supported entity types. This allows Scout
to determine which properties are relevant to items returned for that topic.

Topic labels, descriptions, and entity types are exposed directly from the
catalog at `GET /api/tasks/topics` and rendered as help text under the finder's
topic selector. Query building, selector options, and validation all read the
same catalog; unsupported topic values are rejected.

### How property applicability works

Each `PropertyDef` contains `entity_types` and `topics`:

- `entity_types` specifies the kinds of Wikidata items to which the property
  applies.
- `topics` specifies the topics for which the property is relevant.
- `topics=None` means the property can apply across all compatible topics.
- A property must match both the entity type and topic to be applicable.

Scout uses this information to determine which properties can be selected for a
topic and which task types can be generated.

### Working example

`missing_genre` in `services/property_catalog.py` is a working example. It
uses Wikidata property `P136` (genre), applies to the `musicians` topic, and
uses the `missing_claim` generation rule. Scout can therefore identify
musicians whose Wikidata items do not have a genre statement.

### Unsupported rules stay hidden

A property can be registered in the catalog without being available to
contributors. For example, a property using an unimplemented `future_rule`
will not appear in task selectors or discovery results.

`IMPLEMENTED_RULE_KINDS` lists the rule types with both query-generation and
validation support. The `implemented_properties()` function filters the
catalog to properties ready for use. Keeping unsupported rules hidden prevents
Scout from presenting tasks it cannot correctly generate or verify, while
allowing future properties to be registered safely.

## Campaign management

Campaign management is limited to authorised maintainers. Configure the
comma-separated `CAMPAIGN_MAINTAINERS` environment variable with Wikimedia
usernames (for example, `CAMPAIGN_MAINTAINERS=Alice,Bob`), then sign in through
Wikimedia OAuth. Anonymous visitors are redirected to sign in, and signed-in
users who are not listed receive a `403` response.

Once signed in as a maintainer, the **Campaigns** page and the management
dashboard show a **Create campaign** button. It opens
`/campaigns/manage/new`, where you can configure and save the draft. For local
testing, set the variable in the same shell before starting Scout:

```powershell
$env:CAMPAIGN_MAINTAINERS="YourWikimediaUsername"
python app.py
```

Maintainers use `/campaigns/manage` to:

- create private drafts with a title, description, country or region,
  geographic scope, topic, and one or more missing-property task types drawn
  from the central property catalog; the country field suggests supported
  countries and also accepts a Wikidata QID;
- optionally add a campaign banner image using a direct HTTPS JPG, PNG, or WebP URL hosted on `upload.wikimedia.org` (recommended 1200 x 400 px, 3:1); missing/broken images use Scout's fallback artwork;
- edit an existing campaign, with revision checks that prevent one editor from
  overwriting another editor's changes;
- preview a campaign exactly as contributors will see it; and
- publish, unpublish, or republish a campaign. Publication changes are retained
  in `campaign_publication_history`.

The create and edit forms also offer **Preview matching tasks**, a read-only
sample of up to five open tasks drawn through the same bounded task search used
by the task finder, with clear empty and unavailable states.

New campaigns start as private drafts, so they do not appear in public campaign
browsing or the task API until published. The stored country, topic, and task
types are the same configuration used by
`/api/tasks/campaign/<campaign_id>` to generate contributor tasks, so campaign
settings stay aligned with Scout's task discovery.

See [Campaign management permissions](docs/campaign-permissions.md) for the
permission matrix, role assignment, and authorization checks, and
[Campaign lifecycle](docs/campaign-lifecycle.md) for state definitions,
transition rules, and the review-state decision. Archive is specified as a
future maintainer-only state but is not implemented; delete is out of scope.

The read-only public campaign directory is available at `/campaigns`. It reads
published campaign definitions from Scout's database and loads task results
from the local cache; browsing the directory does not query Wikidata Query
Service directly. The directory can be filtered by catalog topic and campaign
geographic scope; the validated selections are stored in the URL query string
for sharing.

Maintainers can download a privacy-preserving, campaign-level 90-day CSV
export from `/campaigns/manage/analytics.csv`. Signed-in editors also see a
personal 90-day activity summary on the public campaigns page. See
[Campaign analytics export](docs/campaign-analytics-export.md) for included
metrics, access checks, privacy guarantees, and retention.

The signed-in `/contributions` page paginates Wikidata's user-contribution
history while retaining its filter to items opened from Scout. Next and previous
links use short-lived signed continuation cursors; expired or invalid cursors
safely restart at the latest edits with a notice.

## Troubleshooting

Use these checks when Scout does not start, returns no tasks, or cannot connect
to Wikidata or Wikimedia.

### Startup failures

Check dependencies and start Scout from the repository directory:

```bash
python --version
pip install -r requirements.txt -r requirements-dev.txt
python app.py
```

If port `5000` is busy, identify the process before stopping it:

```powershell
Get-NetTCPConnection -LocalPort 5000 -State Listen
```

```bash
lsof -i :5000
```

### Empty task results

Check whether the API is responding:

```bash
curl -i http://127.0.0.1:5000/api/tasks/countries
```

Then try a different country, topic, or property filter. Check the application
terminal for errors and allow time for background task discovery. An empty
result does not necessarily mean the application is broken.

### Wikidata Query Service timeouts

```bash
curl -I https://query.wikidata.org/sparql
```

Check your internet connection, wait briefly, and avoid repeatedly sending the
same request. WDQS may be temporarily unavailable.

Scout logs one `wdqs_telemetry` line per query attempt, for example:

```text
wdqs_telemetry attempt=1 retries=2 status_class=rate_limited status_code=429 elapsed_ms=412 is_retry=False final=False
```

`status_class` is `success`, `rate_limited`, `server_error`, `client_error`,
`timeout`, `connection_error`, or `all_retries_failed`. The line records only
timing, attempt/retry counts and the outcome class; query text and response
bodies are never logged.

### Database-path errors

```bash
python -c "from database.db import get_db_path; from pathlib import Path; p = Path(get_db_path()); print('Database:', p); print('Parent exists:', p.parent.exists()); print('Parent writable:', p.parent.is_dir())"
```

Confirm that `SCOUT_DB_PATH` points to the intended location and that its
parent exists and is writable. Do not delete the database to fix a path error;
it may contain saved task data. By default, Scout uses `data/tasks.db`.

### Wikimedia OAuth failures

On Windows PowerShell:

```powershell
Get-ChildItem Env:SECRET_KEY,Env:WIKIMEDIA_CLIENT_ID,Env:WIKIMEDIA_CLIENT_SECRET,Env:WIKIMEDIA_REDIRECT_URI
```

On macOS or Linux:

```bash
python -c "import os; keys=['SECRET_KEY','WIKIMEDIA_CLIENT_ID','WIKIMEDIA_CLIENT_SECRET','WIKIMEDIA_REDIRECT_URI']; print('\n'.join(f'{key}: {bool(os.environ.get(key))}' for key in keys))"
```

Confirm the OAuth credentials and redirect URI match the registered Wikimedia
application, and set a stable `SECRET_KEY`. Never publish or commit the client
secret. Browsing Scout does not require Wikimedia login.

## Main files

- `app.py` — starts the Flask application.
- `templates/index.html` — finder page.
- `routes/tasks.py` — task API.
- `data/seed_campaigns.json` - published campaign definitions.
- `database/seed_campaigns.py` - repeatable campaign database import.
- `migrations/` - versioned campaign schema migrations, runner, and rollback CLI.
- `services/campaign_lifecycle.py` - canonical campaign states and transition rules.
- `services/property_catalog.py` - topics and missing-property definitions.
- `services/sparql_builder.py` - Wikidata queries.
- `tests/mock_wikidata.py` - deterministic offline WDQS/wbgetentities mock service.
- `tests/release_smoke.py` - release smoke check against a temporary database.
- `data/tasks.db` - local SQLite database.

## Wikidata Glossary

- **QID (Wikidata Identifier):** A unique code assigned to each Wikidata item. For example, Q1033 identifies Nigeria.

- **Property:** A field used to describe an item, such as date of birth or country.

- **Claim:** An assertion that connects an item to a value using a property.

- **Statement:** A claim that may include qualifiers and references to provide additional details and supporting evidence.

- **Reference:** A source that supports information in a Wikidata statement, such as a reliable website, book, or publication.

- **WDQS (Wikidata Query Service):** A service that allows users to search and retrieve Wikidata information using queries.

- **Task pool:** A collection of editing tasks available for editors to find and complete in Scout.
