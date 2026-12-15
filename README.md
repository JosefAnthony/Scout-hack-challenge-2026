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

Open <http://127.0.0.1:5000> in your browser.

The current homepage searches for **Nigerian musicians missing dates of birth**. Scout queries Wikidata directly when you click **Find tasks** and caches successful direct results for 15 minutes by default. Set `SCOUT_SEARCH_TTL` to change this lifetime in seconds; failed queries leave existing cached results untouched.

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


## Run tests

With the virtual environment activated, install the Chromium browser required by the accessibility tests:

```bash
python -m playwright install chromium
```

Run the complete test suite, including accessibility regression tests:

```bash
python -m pytest
```

The tests use mocked Wikidata responses and do not require network access.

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

## Optional Wikimedia login

Browsing works without login. To enable Wikimedia OAuth locally, set:

```powershell
$env:SECRET_KEY="replace-with-a-random-secret"
$env:WIKIMEDIA_CLIENT_SECRET="your-client-secret"
$env:WIKIMEDIA_REDIRECT_URI="your-registered-callback-url"
```

The OAuth callback must be registered with Wikimedia. Never commit the client secret.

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

New campaigns start as private drafts, so they do not appear in public campaign
browsing or the task API until published. The stored country, topic, and task
types are the same configuration used by
`/api/tasks/campaign/<campaign_id>` to generate contributor tasks, so campaign
settings stay aligned with Scout's task discovery.

See [Campaign management permissions](docs/campaign-permissions.md) for the
permission matrix, role assignment, and authorization checks. Archive and
delete actions are not currently available.

The read-only public campaign directory is available at `/campaigns`. It reads
published campaign definitions from Scout's database and loads task results
from the local cache; browsing the directory does not query Wikidata Query
Service directly.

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
- `data/seed_campaigns.json` — published campaign definitions.
- `database/seed_campaigns.py` — repeatable campaign database import.
- `services/property_catalog.py` — topics and missing-property definitions.
- `services/sparql_builder.py` — Wikidata queries.
- `data/tasks.db` — local SQLite database.
User Guide 
