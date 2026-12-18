# Missing-genre inline editor: single vs multiple genre values

This document records the MVP decision for the `missing_genre` inline editor.
It is the reference for the frontend registration in `static/task-editor.js`
and the expected backend edit payload contract.

## Decision

**Decision: the MVP `missing_genre` inline editor accepts one genre value per
submission.**

The form exposes a single required text field named `genre`. The payload
builder emits that value as a scalar `genre` string (trimmed, or `null` when
empty) and never as an array or a `genres` field. Contributors who need to add
more than one genre save each genre in a separate submission.

## Context

- `missing_genre` tasks target Wikidata property P136 (genre) for musicians.
- The task generator selects items with no P136 statement
  (`FILTER NOT EXISTS { ?item wdt:P136 ?genre. }`), so the task represents a
  gap where no genre statement exists yet.
- Inline editing is registry-driven through `TASK_TYPE_EDITOR_REGISTRY` in
  `static/task-editor.js`, shared by the task finder and task detail page.

## Rationale

One genre per submission is the right scope for the initial implementation:

- **Simpler form and accessibility surface.** The shared scaffold already
  renders labelled, required text inputs with help text and accessible field
  validation. A multi-value control would need tag entry, add/remove actions,
  keyboard behavior, and error handling for individual entries.
- **Unambiguous payload.** A scalar string or `null` is easy for the frontend
  builder and backend validation to agree on. Multiple values would introduce
  array validation, duplicate detection, ordering, and partial-failure rules.
- **Matches the missing-data gap.** The generated task exists because the item
  has no P136 statement at all. Capturing the primary genre resolves the
  initial gap; further genres can follow as separate saves.
- **Consistent with current editor fields.** The existing `missing_reference`
  editor uses one scalar `statementId` value, so a single `genre` value fits
  the current task-editor payload style.

Multiple genres are valid on Wikidata, so multi-value support is a reasonable
follow-up. It is intentionally deferred until the MVP form and payload
contract have been validated with contributors.

## Frontend form requirements

Implemented by the `missing_genre` registration in `static/task-editor.js`:

- The task-specific field is first, followed by the shared `label`, `action`,
  and `hint` fields from `createCommonTaskFields()`.
- The field is configured as:

  | Property | Value |
  | --- | --- |
  | `name` | `genre` |
  | `label` | `Genre value` |
  | `type` | `text` (single-line input) |
  | `required` | `true` |
  | `multiple` | `false` |
  | `requiredMessage` | `Enter one genre value.` |

- Help text explains that the field accepts one genre per save (for example,
  `Afrobeats` or a genre item ID such as `Q1234`) and that additional genres
  are added in separate submissions.
- The rendered control is a single `<input name="genre">` without the HTML
  `multiple` attribute or repeatable rows.
- `buildPayload(task, values)` trims the entered value and stores it as
  `genre: string | null` on the task payload. It does not emit a `genres`
  array.

## Backend payload contract

A `missing_genre` edit payload carries the shared task fields plus one scalar
genre value:

```json
{
  "qid": "Q42",
  "taskType": "missing_genre",
  "label": "Example Musician",
  "action": "Add the genre and cite a reliable source",
  "hint": "Check album liner notes or music journalism.",
  "genre": "Q1234"
}
```

Requirements:

- `genre` is a single trimmed, non-empty string or `null`.
- Arrays, objects, and a separate `genres` field are not part of the MVP
  contract. Multiple genres require separate submissions.
- Future backend task validation should treat `genre` as an optional scalar
  string or `null`, keeping task dictionaries without `genre` valid and
  rejecting arrays or other types.
- When a backend edit submission endpoint is added, it must validate the
  payload against this single-value contract before persisting or forwarding
  the edit.

## Server-side entity validation

`POST /api/tasks/edits` requires an existing item ID in `changes.genre`, and in
`changes.placeOfBirth` for `missing_place_of_birth`. Genre names are rejected.

| Result | Status | `code` |
| --- | --- | --- |
| Empty, malformed or nonexistent ID | 422, with `field` | `entity_required`, `entity_invalid_id`, `entity_not_found` |
| Wikidata could not be checked | 503, `retryable: true` | `entity_lookup_unavailable` |

The check confirms that the item exists, not that it is a genre or a place.

## Related implementation tasks

| Area | Change needed | Status |
| --- | --- | --- |
| Task-type editor registry (`static/task-editor.js`) | Add the single required `genre` field and scalar payload builder for `missing_genre`. | Implemented |
| Backend task payload validation | Accept optional scalar `genre` string/`null` and reject arrays or other types. | Follow-up |
| Shared form scaffold (`static/task-editor.js`) | No change required; the existing required text field handles label, help text, required indicator, and validation. | No change needed |
| Finder and task detail integration (`templates/index.html`, `templates/task_detail.html`) | No change required; both pages render and save through the registry. | No change needed |
| Backend edit submission endpoint | Accept one `genre` string/`null`, reject arrays/`genres`, and validate before saving or forwarding. | Follow-up; no backend edit endpoint exists yet |
| Multi-genre support | Add a repeatable/tag-style field component, define an array payload (for example `genres`, or a versioned contract), add deduplication/validation rules and browser tests, then update this document. | Out of scope for MVP |

## Verification

- `tests/test_browser_smoke.py::test_browser_smoke_missing_genre_single_value_editor`
  covers the single required genre field, help text, empty-value validation,
  save flow, persisted value on reopen, and the scalar payload builder.

