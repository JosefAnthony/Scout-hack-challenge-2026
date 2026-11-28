# Scout

Scout finds gaps in African knowledge on Wikidata and turns them into small,
doable editing tasks — a field guide for closing content gaps one fact at a
time.

## What it does

Scout discovers people (musicians, writers, politicians, actors, scientists,
women scientists and footballers) whose Wikidata records are incomplete —
missing birth dates, descriptions, genres or references — and presents each gap
as a task with a clear explanation, a suggested action, a difficulty rating and
source-search guidance.

Discovery runs in the background, not on page loads. Each Wikidata Query
Service (WDQS) query returns at most **20** tasks; a scheduled job validates
them with the Wikidata API, stores them in a growing local pool, and advances a
per-filter cursor so later batches surface different items. As editors fix
gaps, those items drop out of WDQS results and the pool keeps growing instead
of being pinned to the first 20 hits.

## Quick start

```
python -m venv venv
venv\Scripts\activate        # Windows
pip install -r requirements.txt -r requirements-dev.txt
python database/init_db.py   # or just start the app — schema is created automatically
python app.py                # http://localhost:5000
```

## Sign in with Wikimedia (OAuth 2.0)

Sign-in is optional: browsing and the API work without an account. When it is
configured, the header shows a **Login** link that sends editors through
Wikimedia's OAuth 2.0 flow and back with their username.

The consumer is registered as **Scout [2.0]**
(`7c2ca2c5f503c0ca3bdcf9e15af46a1c`) with the identity-verification grant only:
Scout can read the username, but cannot read pages or edit on the editor's
behalf. The access token is used once to fetch the profile and is not stored in
the session; only `username`, `sub` and the Wikidata edit count are kept. The
edit count comes from the public Wikidata API, not the global SUL count in the
OAuth profile.

| Variable | Purpose |
|---|---|
| `SECRET_KEY` | Signs the session cookie. Generate with `python -c "import secrets; print(secrets.token_hex(32))"`. |
| `WIKIMEDIA_CLIENT_ID` | Consumer key. Defaults to the Scout consumer above. |
| `WIKIMEDIA_CLIENT_SECRET` | Consumer secret. Required; never commit it. |
| `WIKIMEDIA_REDIRECT_URI` | Must match the registration exactly: `https://scout.toolforge.org/auth/callback`. |
| `SESSION_COOKIE_SECURE` | `true` in production (HTTPS only). |

PowerShell:

```powershell
$env:SECRET_KEY="..."
$env:WIKIMEDIA_CLIENT_SECRET="..."
$env:WIKIMEDIA_REDIRECT_URI="https://scout.toolforge.org/auth/callback"
python app.py
```

The consumer allows one fixed callback URL, so a local server on
`127.0.0.1:5000` cannot complete the round trip. Test the flow on
`scout.toolforge.org`, or register a second consumer for local development.

On Toolforge, set the same variables and restart the webservice:

```bash
toolforge envvars create SECRET_KEY "..."
toolforge envvars create WIKIMEDIA_CLIENT_SECRET "..."
toolforge envvars create WIKIMEDIA_REDIRECT_URI "https://scout.toolforge.org/auth/callback"
toolforge envvars create SESSION_COOKIE_SECURE "true"
```

Auth tests mock the Wikimedia endpoints and need no network:
`python -m pytest tests/test_auth.py`.

Signed-in editors have a **Contributions** link in the header. Scout records
which task items they open from Scout, then `/contributions` shows their recent
public Wikidata edits to those items. The full Wikidata history is linked from
that page.

## Configurable property catalog

`services/property_catalog.py` is the single source of truth for topics and
missing-property tasks. Each `PropertyDef` records the Wikidata property ID (or
the RDF pseudo-property `schema:description`), label, description, category,
applicable topics, applicable entity types, difficulty, UI copy and a
declarative generation rule. The query builder, validation service, task copy,
discovery combos, selectors and campaign checks all derive from it, so adding a
property does not require a new SPARQL branch. A property is exposed only when
its rule kind is implemented and its required configuration is present; planned
or incomplete rules stay in the registry but cannot be selected or discovered.

**Any missing property** is not a hardcoded list. It expands to the ready,
applicable properties for the selected topic, then runs the existing per-property
WDQS batches and links results back to the broad filter. No user-facing request
combines every gap into one expensive query.

The current catalog version is `1` and seeds five stable task IDs:
`missing_birthdate`, `missing_genre`, `missing_description`,
`missing_reference` and `missing_official_website`. Descriptions and references
remain separate categories.
Task IDs are intentionally stable because they are database keys, combo keys
and campaign references.

## Discovery, validation and caching

`discover_tasks.py` is the only WDQS client in the background pipeline (it also
refreshes the country cache):

- **Batched queries.** `services/sparql_builder.py` sets `QUERY_LIMIT = 20`
  and `MAX_QUERY_LIMIT = 20`. Queries project only `?item ?topicName ?taskType`,
  use `FILTER NOT EXISTS` instead of `MINUS`, and drop `SERVICE wikibase:label`.
  Labels come from one batched `wbgetentities` call instead. Large occupations
  such as footballers use a 2,000-item candidate subquery with a `runFirst`
  hint so WDQS does not scan the whole class; the outer query still returns at
  most 20 gaps.
- **Per-combo cursor.** `combo_state` stores a WDQS `OFFSET` for every concrete
  country/topic/type combination. A full batch advances it by 20; a short or
  empty batch resets it to 0 so newly opened gaps are found on the next cycle.
  OFFSET is used only by this background job — never by an interactive request.
- **Freshness check.** `services/validation_service.py` checks up to 50 QIDs
  per Wikidata API request and marks fixed gaps `resolved_at` so they leave
  every pool. The page being shown is also revalidated (memoized for 10
  minutes). API failures fail open; cached tasks are shown rather than hidden.
- **Growing pool.** Tasks are stored once per `(qid, task_type)` in `tasks` and
  linked to every matching filter combination through `combo_tasks`.
  `seen_tasks` prevents the same item being rediscovered for a combo.
- **Fast pages.** Finder, campaign and country requests read SQLite only.
  Pagination is keyset (`task_id < cursor`), never SQL `OFFSET`. An empty pool
  queues a refresh and returns immediately. The button labelled "Refresh from
  Wikidata" does the same and serves the current pool with `discovering: true`
  and `X-Scout-Cache: queued`; the page polls for up to a minute so new results
  appear without a manual reload.
- **On-demand filters.** A continuous worker drains `refresh_requests` first,
  two concrete WDQS batches every 30 seconds when the queue is busy, and defers
  the rest of a broad filter to the next cycle. Fresh user selections have
  higher priority than those leftovers and a failed selection keeps its
  priority when retried. Failed batches are retried after five minutes; a
  routine sweep still refreshes stale combos hourly, but only when no user
  request is waiting. Every valid country/topic/type selection is expanded
  into real queries — missing genre is only queried for musicians, where the
  property applies.
- **Graceful failures.** WDQS timeouts and 429s get two bounded retries in
  `utils/fetcher.py`; a failed batch leaves the cursor and cached pool intact.
- **Country cache.** The worker refreshes the sovereign-state list from WDQS.
  `/api/tasks/countries` reads the cached list (or bundled seed if the database
  is empty) and never queries Wikidata.

On Toolforge, point the webservice and the discovery job at the same persistent
database so the pool survives restarts:

```bash
toolforge envvars create SCOUT_DB_PATH /data/project/scout/scout/data/tasks.db
```

Run the continuous worker (queued filter refreshes are handled first, with a
routine sweep once an hour):

```bash
toolforge jobs delete scout-discover-tasks
toolforge jobs run scout-discover-worker \
  --image tool-scout/tool-scout:latest \
  --command "python /workspace/discover_tasks.py --worker" \
  --continuous --mount all
```

The older `refresh_tasks.py` and `refresh_searches.py` scripts remain available
for manual one-offs but are not needed by the background pipeline. Failed
queries never destroy existing cached tasks.

## API

Base path: `/api/tasks`

### `GET /api/tasks/` — tasks

| Param | Default | Notes |
|---|---|---|
| `country` | `all` | `all`, a name, slug or QID (`nigeria`, `burkina_faso`, `Q1033`), or `africa` for continent-wide |
| `topic` | `all` | `all`, `musicians`, `writers`, `politicians`, `actors`, `scientists`, `women_scientists`, `footballers` |
| `type` | `any` | `any`, `missing_birthdate`, `missing_genre`, `missing_description`, `missing_reference` |
| `difficulty` | — | Optional: `beginner`, `intermediate`, `general` |
| `limit` | `20` | 1–20 (one batch) |
| `cursor` | — | Keyset cursor from the previous response's `nextCursor` |
| `live` | `0` | `1` queues a background refresh and returns the current pool immediately |
| `meta` | `0` | Accepted for compatibility; responses are always the object below |

Response:

```json
{
  "tasks": [
    {
      "qid": "Q4938872",
      "label": "Bola Abimbola",
      "country": "Nigeria",
      "topic": "musicians",
      "taskType": "missing_birthdate",
      "message": "Missing date of birth",
      "action": "Find and add a valid birth date from a reliable source",
      "property": "Date of Birth (P569)",
      "wikidataUrl": "http://www.wikidata.org/entity/Q4938872",
      "difficulty": "beginner",
      "hint": "Try the person's Wikipedia article, obituaries…",
      "fetchedAt": "2026-10-27T12:00:00+00:00",
      "id": 123,
      "discoveredAt": "2026-11-24T09:00:00+00:00"
    }
  ],
  "total": 42,
  "limit": 20,
  "cursor": null,
  "nextCursor": 104,
  "capped": false,
  "sampled": false,
  "discovering": false
}
```

`X-Scout-Cache` is `queued` for `live=1`, `hit` for a warm combo, or `miss`
before a combo has been discovered. Errors: `400` for unknown
country/topic/type/difficulty or bad paging values, `500` for unexpected
server errors. Requests never query WDQS; background discovery failures keep
the existing pool intact.

### `GET /api/tasks/countries` — supported countries

Array of `{qid, name, iso2}` (iso2 may be `null`), starting with the `africa`
entry (`Q15`). Served from the database, refreshed by the scheduled discovery
job; falls back to the bundled seed when the database is empty. Never queries
Wikidata.

### `GET /api/tasks/campaigns` — curated campaigns

### `GET /api/tasks/campaign/<id>` — run a campaign

Returns up to 20 merged tasks from the pool, queueing a background refresh
when a campaign's pool is empty. `404` if unknown. An empty pool returns an
empty list rather than breaking the campaigns page.

## Tests

```
python -m pytest tests/
```

All tests mock the Wikidata endpoints — no network needed.

## Deployment (Toolforge)

The repo lives in a Toolforge Git repo (`toolforge-repos/scout`). Typical flow:

```
git add -A
git commit -m "Describe the change"
git push origin main
```

Then on Toolforge, from the tool account:

```
become <tool-name>
toolforge build start https://gitlab.wikimedia.org/toolforge-repos/scout.git
toolforge webservice restart
```

Adapt the backend/version to the tool's existing setup if starting from
scratch. `gunicorn` is pinned in `requirements.txt` if a custom webserver
command is used.

## Limitations

- The country selector supports worldwide sovereign states; territories are not included yet.
- Campaigns are curated by hand.
- `missing_reference` currently checks the citizenship statement for references.
- Discovery lags edits by up to one hourly job run; on-page validation narrows
  that window to the current batch.
