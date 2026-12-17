# Inline edit funnel analytics

This document defines the privacy-safe event schema and recording points for
Scout's inline task editing workflow. It covers the frontend emitter, the
backend endpoint and recorder, and the aggregate storage table.

## Event schema

Every event payload is a JSON object with exactly two fields:

| Field | Type | Required | Rules |
| --- | --- | --- | --- |
| `event` | string | Yes | One of the allowlisted event names below. |
| `taskType` | string | Yes | One of the implemented task types from `services/property_catalog.py` (for example `missing_birthdate`, `missing_genre`, `missing_description`, `missing_reference`, `missing_official_website`, or `missing_place_of_birth`). |

Example payload:

```json
{
  "event": "editor_opened",
  "taskType": "missing_genre"
}
```

The backend accepts `task_type` as an input alias and normalizes it to
`taskType`. No other fields are allowed. Unknown fields, missing values,
unsupported task types, and malformed values are rejected with HTTP 400 and are
never recorded.

## Tracked events

| Event | When it is recorded |
| --- | --- |
| `editor_opened` | An inline editor becomes visible on the task finder or task detail page. |
| `editor_cancelled` | An open editor closes without a successful save (Cancel, Escape, toggle, switching tasks, discard confirmation, or navigation away). |
| `editor_submitted` | A validated editor form starts a save attempt. |
| `editor_succeeded` | The save attempt commits its payload successfully. |
| `editor_already_resolved` | The backend edit workflow reports that the target task was already resolved. |
| `editor_conflicted` | The backend edit workflow reports a conflict, such as a stale task revision. |
| `editor_failed` | A save attempt fails because of a frontend exception or a backend failure outcome. |

## Privacy guarantees

The schema is deny-by-default and collects no free-text content or personal
data:

- Only the event name and catalog task type are sent by the frontend. Form
  values (label, action, hint, genre, language, statement selection, description
  text), task labels, QIDs, usernames, OAuth tokens, session data, IP
  addresses, and arbitrary metadata are not part of the payload.
- The backend validator rejects any unexpected field instead of storing it.
- The frontend default recorder sends requests with `credentials: "omit"` and
  `referrerPolicy: "no-referrer"`, so analytics requests do not carry session
  cookies or referrer URLs.
- The `POST /api/tasks/editor-events` route does not read the signed-in session
  or store any per-user record.
- Production storage aggregates counts by event, task type, and UTC date only.

## Backend module and storage

`services/edit_analytics.py` is the canonical schema and recording module:

- `EDIT_FUNNEL_EVENTS` / `EDIT_EVENT_TYPES`: allowlisted event names.
- `validate_edit_event(payload)`: validates and returns the canonical
  `{ "event", "taskType" }` payload.
- `record_edit_event(event, task_type=None, recorder=None)`: validates and
  records one event.
- `record_event`: alias of `record_edit_event`.
- `record_edit_outcome(task_type, outcome)`: maps backend edit outcomes
  (`succeeded`, `already_resolved`, `conflict`, `failed`) to the corresponding
  funnel event.
- `DatabaseEditEventRecorder`: default recorder that increments aggregate rows
  in `edit_funnel_analytics_daily`.
- `FakeEditEventRecorder`: in-memory recorder for automated tests.
- `set_edit_event_recorder()` / `reset_edit_event_recorder()`: swap or restore
  the process-wide recorder.

The SQLite table is created by `ensure_schema()` in `database/db.py`:

```sql
CREATE TABLE edit_funnel_analytics_daily (
    event TEXT NOT NULL,
    task_type TEXT NOT NULL,
    metric_date TEXT NOT NULL,
    event_count INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (event, task_type, metric_date)
);
```

Rows are retained for 90 UTC calendar days; older rows are deleted whenever an
event is recorded. There are no QID, username, label, form-value, IP, or
session columns.

## Workflow integration

- **Frontend emitter:** `static/edit-analytics.js` exposes
  `window.ScoutEditAnalytics.recordEvent(event, taskType)`. The default
  recorder posts the validated payload to `POST /api/tasks/editor-events` as a
  best-effort `keepalive` request. Analytics failures are swallowed and never
  block editing.
- **Frontend fake recorder:** automated browser tests can call
  `ScoutEditAnalytics.createFakeEditEventRecorder()` and
  `ScoutEditAnalytics.setEditEventRecorder(recorder)`; `recorder.events`
  contains the exact payloads that would have been sent.
- **Shared editor (`static/task-editor.js`):**
  - `mountSingle.openEditor()` records `editor_opened`.
  - `commitEditorForm()` records `editor_submitted`, then
    `editor_succeeded` on success or `editor_failed` if payload building or
    committing throws.
  - `mountSingle` close paths record `editor_cancelled` when an open editor
    closes without saving; successful saves pass `source: "saved"` so they are
    not counted as cancellations.
- **Task finder (`templates/index.html`):** opening a card editor records
  `editor_opened`; Cancel, Escape, toggle, task switching, and clean/discarded
  history closes record `editor_cancelled`.
- **Backend route (`routes/tasks.py`):** `POST /api/tasks/editor-events`
  validates the payload and forwards it to `record_edit_event()`; valid events
  return HTTP 204.
- **Backend edit outcomes:** backend edit handling should call
  `record_edit_outcome(task_type, outcome)` for success, already-resolved,
  conflict, and failure outcomes. This exposes all seven events through the
  same validated schema.

## Testing

- `tests/test_edit_analytics.py` covers schema validation, all seven event
  names, task type categorization, rejection of free-text/personal fields,
  outcome mapping, fake recorder behavior, aggregate database storage, and the
  backend endpoint.
- `tests/test_browser_smoke.py::test_browser_smoke_inline_edit_funnel_analytics`
  drives the real inline editor with the frontend fake recorder and verifies
  opened, cancelled, submitted, succeeded, and failed events, payload privacy,
  and valid task-type payloads.
