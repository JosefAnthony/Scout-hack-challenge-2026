# Scout

Scout finds gaps in African knowledge on Wikidata and turns them into small,
doable editing tasks — a field guide for closing content gaps one fact at a
time.

## What it does

Scout queries the [Wikidata Query Service](https://query.wikidata.org) for
people (musicians, writers, politicians, actors, scientists) whose records are
incomplete — missing birth dates, descriptions, genres or references — and
presents each gap as a task with a clear explanation, a suggested action, a
difficulty rating and source-search guidance.

## Quick start

```
python -m venv venv
venv\Scripts\activate        # Windows
pip install -r requirements.txt -r requirements-dev.txt
python database/init_db.py   # or just start the app — schema is created automatically
python app.py                # http://localhost:5000
```

## Refreshing the cache

Ordinary page requests are served from the SQLite cache (`data/tasks.db`).
Refresh it with:

```
python refresh_tasks.py                    # refresh cached combos + country list
python refresh_tasks.py --countries nigeria,ghana
python refresh_tasks.py --all              # sweep all 54 African countries (slow)
python refresh_tasks.py --skip-countries   # tasks only
```

Failed queries keep the previous cache — a refresh never destroys valid data.
The country dropdown includes sovereign states worldwide, plus an Africa-wide
option. Countries are refreshed from Wikidata; the bundled 54-country African
seed remains the fallback. `--all` continues to refresh tasks for African
countries only.

## API

Base path: `/api/tasks`

### `GET /api/tasks/` — tasks

| Param | Default | Notes |
|---|---|---|
| `country` | `all` | `all`, a name, slug or QID (`nigeria`, `burkina_faso`, `Q1033`), or `africa` for continent-wide |
| `topic` | `all` | `all`, `musicians`, `writers`, `politicians`, `actors`, `scientists`, `women_scientists` |
| `type` | `any` | `any`, `missing_birthdate`, `missing_genre`, `missing_description`, `missing_reference` |
| `difficulty` | — | Optional: `beginner`, `intermediate` |
| `limit` | `20` | 1–50 |
| `offset` | `0` | Paging |
| `live` | `0` | `1` queries Wikidata live (default serves cache only) |
| `meta` | `0` | `1` returns `{tasks, total, limit, offset}` instead of a bare array |

Default response (backward compatible): JSON array of task objects:

```json
[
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
    "fetchedAt": "2026-10-27T12:00:00+00:00"
  }
]
```

Errors: `400` for unknown country/topic/type/difficulty or bad paging values,
`502` when the Wikidata Query Service is unreachable.
Broad `all`/`any` filter combinations query Wikidata directly; specific
combinations continue to use the local cache unless `live=1` is requested.

### `GET /api/tasks/countries` — supported countries

Array of `{qid, name, iso2}` (iso2 may be `null`), starting with the `africa`
entry (`Q15`). Served from the database; falls back to the bundled seed when
the database is empty. Never queries Wikidata.

### `GET /api/tasks/campaigns` — curated campaigns

### `GET /api/tasks/campaign/<id>` — run a campaign

Queries Wikidata live and returns up to 30 merged tasks. `404` if unknown.

## Tests

```
python -m pytest tests/
```

All tests mock the Wikidata Query Service — no network needed.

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
toolforge webservice start --backend=kubernetes python3.11
```

Adapt the backend/version to the tool's existing setup. `gunicorn` is pinned in
`requirements.txt` if a custom webserver command is used.

## Limitations

- The country selector supports worldwide sovereign states; territories are not included yet. `refresh_tasks.py --all` still refreshes the African-country cache only.
- Campaigns are curated by hand and hit Wikidata live by design.
- `missing_reference` currently checks the citizenship statement for references.
