# Inline edit network and upstream retry guidance

Inline edit error responses include structured outcome metadata so the editor
never claims an edit failed when a write may already have succeeded.

## Structured response fields

Error responses from `POST /api/tasks/edits` include:

| Field | Values | Meaning |
| --- | --- | --- |
| `code` | documented edit error code | Translation lookup key in `static/locales/en.json`. |
| `outcome` | `not_applied` or `unknown` | Whether the server can confirm that no write occurred. |
| `retryable` | `true` or `false` | Whether a plain retry is safe without checking the item first. |
| `error` | server text | API/debug detail only; frontend never displays it raw. |
| `fieldErrors` / `fieldErrorCodes` | validation maps | Field-specific validation details and localization codes. |

## Outcome rules

| Scenario | HTTP | `code` | `outcome` | `retryable` | UI behavior |
| --- | --- | --- | --- | --- | --- |
| Request timeout / network error (client-side) | n/a | `network_timeout` / `network_error` | `unknown` | `false` | Show uncertain-outcome guidance, item link, disable Save until the editor is reopened. |
| Timeout during write | `504` | `upstream_timeout` | `unknown` | `false` | Same uncertain-outcome guidance; no duplicate submission. |
| Failure during write commit/update | `502` | `upstream_outcome_unknown` | `unknown` | `false` | Same uncertain-outcome guidance; no duplicate submission. |
| Confirmed pre-write upstream failure | `502` | `upstream_failure` | `not_applied` | `true` | Tell the user no changes were saved; Save/retry stays available. |
| Unexpected route failure | `502` | `upstream_outcome_unknown` | `unknown` | `false` | Treat as uncertain and guide manual verification. |
| Validation, conflict, already-resolved, disabled, read-only, CSRF, invalid request | `400`/`403`/`409` | existing documented codes | `not_applied` | depends on code | Existing field/alert/reload handling. |

## Unknown-outcome guidance

When `outcome` is `unknown` (or a legacy timeout/5xx response without structured
metadata), the editor:

1. Displays a localized message that explicitly says Scout could not confirm
   whether the change was saved.
2. Shows localized instructions to check the item on Wikidata and, if the
   change is missing, close and reopen the editor before retrying.
3. Provides a keyboard-focusable **Check item on Wikidata** link targeting the
   task item (`https://www.wikidata.org/wiki/<qid>` or the task's
   `wikidataUrl`), opened in a new tab with `rel="noopener"`.
4. Disables the Save button, blocks programmatic submits while
   `data-outcome-uncertain="true"`, and sends no automatic retry request.
5. Clears the uncertain state only when the editor is explicitly reloaded,
   closed, or reopened.

## Confirmed-failure guidance

When the backend confirms `outcome: "not_applied"` and `retryable: true`, the
localized message explains that no changes were saved and that retrying is
safe. The Save button remains enabled for an explicit user-triggered retry;
there are no automatic retries.

## Verification

- `tests/test_inline_edit_retry_guidance.py` covers confirmed pre-write
  upstream failure, write timeout, locked-database timeout, uncertain write
  failure, unexpected route failure, and structured metadata for validation
  and conflict outcomes.
- `tests/test_browser_smoke.py::test_browser_smoke_inline_edit_network_retry_guidance`
  covers client timeout, network error, server timeout, unknown upstream
  outcome, confirmed failure, retry safety, guidance/link display, disabled
  Save state, and absence of automatic duplicate requests.
