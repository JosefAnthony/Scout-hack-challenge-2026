# Campaign flow map


## Summary

Campaigns are rows in SQLite. A campaign is a saved filter (country + topic + task types); it does not own tasks. A background worker discovers tasks from Wikidata into a shared pool, and the campaign page reads from that pool using keys of the form `country|topic|task_type`.

## Flow

**Definition**
`data/seed_campaigns.json` or the maintainer forms → `services/campaigns.py` → tables `campaigns` and `campaign_task_types`

**Task generation**
`discover_tasks.py` (includes published campaigns, plus queued requests) → Wikidata query → `tasks` table, linked to pool keys through `services/cache_service.py`

**Use**
`/campaigns` → `GET /api/tasks/campaigns` → "run" button or `/campaigns/<id>` → `GET /api/tasks/campaign/<id>` → `get_pool_page()` → task list → `POST /api/tasks/visits` records the open

## Routes

| Method | URL | Purpose | Access |
|---|---|---|---|
| GET | `/campaigns` | List page | Public |
| GET | `/campaigns/<id>` | Detail page, counts a view | Published only |
| GET | `/campaigns/manage` | Dashboard | Maintainer |
| GET, POST | `/campaigns/manage/new` | Create | Maintainer |
| GET, POST | `/campaigns/manage/<id>/edit` | Edit, with revision check | Maintainer |
| GET, POST | `/campaigns/manage/<id>/preview` | Preview page | Maintainer |
| POST | `/campaigns/manage/<id>/publication` | Publish or unpublish | Maintainer |
| POST | `/campaigns/manage/tasks-preview` | Sample up to 5 tasks | Maintainer |
| GET | `/campaigns/manage/analytics.csv` | 90-day export | Maintainer |
| GET | `/api/tasks/campaigns` | List as JSON, with activity if signed in | Public |
| GET | `/api/tasks/campaign/<id>` | Campaign tasks | Published only |
| POST | `/api/tasks/campaign/<id>/refresh` | Queue rediscovery | No login check in handler |
| POST | `/api/tasks/visits` | Record a task open | Signed in (otherwise ignored) |

Page routes are in `app.py`; `/api/tasks/*` routes are in `routes/tasks.py`. Maintainers come from the `CAMPAIGN_MAINTAINERS` environment variable.

## Files and dependencies

| File | Role |
|---|---|
| `services/campaigns.py` | Read, validate, create, update, publish, preview, user activity |
| `services/campaign_lifecycle.py` | State rules (archive and restore are not implemented) |
| `services/campaign_dates.py` | Date validation and schedule status |
| `services/campaign_analytics.py` | Views, opens, completions |
| `services/property_catalog.py` | Valid topics and task types |
| `services/country_service.py` | Turns a stored country into a name and QID |
| `services/cache_service.py` | Task pool, paging, refresh queue |
| `services/task_search.py`, `services/task_types.py` | Live search and task building |
| `database/db.py`, `database/seed_campaigns.py` | Schema and seeding |
| `migrations/versions/001`–`003` | Campaign, publication history and analytics tables |
| `templates/campaigns.html`, `campaign_detail.html` | Public pages, with inline JavaScript |
| `templates/campaign_{manage,create,edit,preview}.html` | Maintainer pages |
| `static/campaign-task-preview.js`, `campaign-image.js`, `visit-tracking.js`, `task-labels.js` | Browser behaviour |
| `tests/test_campaign*.py` | Campaign tests |
| `docs/campaign-*.md` | Lifecycle, permissions, export |

## Reusable components

- `validate_campaign_update()` for any new way of saving a campaign.
- `search_tasks()` and `preview_campaign_tasks()` for read-only task sampling.
- `make_search_key()`, `get_pool_page()` and `queue_refresh()` for the task pool.
- `_require_campaign_maintainer()` and the CSRF helpers in `app.py`.
- `_account.html` and `_language_selector.html` template partials.

The create, edit and preview handlers repeat the same form-reading code even though `_campaign_form_values()` already exists. This is an easy cleanup.

## Problems and migration risks

**Reproduced**

1. **Campaign paging can skip tasks.** With two task types and a page size of 3, only 6 of 9 test tasks were returned. `run_campaign()` merges the lists by task type, cuts to the limit, then uses the last task ID as the cursor for every type.

**Found by reading the code (not tested in a browser)**

2. **"Open in task finder" appears not to apply the campaign.** It links to `/?campaign=<id>`, but `restoreSearch()` in `index.html` only reads `country`, `topic` and `type`.
3. **The README and seeding disagree.** The README says re-seeding updates existing campaigns, but the code uses `ON CONFLICT(id) DO NOTHING`. Editing the JSON will not change existing rows.
4. **Task attribution can shift.** `tasks` is unique on `(qid, task_type)`, and a later save overwrites `country` and `topic`. Analytics match on those columns.
5. **Completion counts are not Scout-specific.** The CSV export counts matching tasks marked resolved, whoever fixed them.
6. **Dates do not restrict tasks.** `run_campaign()` does not check the start or end date.

**Take care when migrating**

- Campaign IDs are used in URLs and analytics, so keep them stable.
- The `country` column can hold a seed name (`nigeria`) or a QID, so always resolve it.
- Downgrading migration 001 deletes campaign data. Back up first.
- Schema setup is split between `database/db.py` and `migrations/`.

## Verification

All 79 tests in `tests/test_campaign*.py` passed. The full test suite, browser tests, live Wikidata queries and the deployed app were not checked.
