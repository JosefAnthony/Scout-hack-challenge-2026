# Inline edit localization and error-code mapping

The inline editor maps structured backend error codes to translation keys
instead of displaying raw server `error`, `fieldErrors`, or conflict text.
English source translations live in `static/locales/en.json` and are served to
pages by `services/translations.py` (injected as
`window.SCOUT_I18N_CATALOGS`). The shared frontend translator is
`static/i18n.js` (`window.ScoutI18n`).

## Top-level edit error codes

| Backend `code` | Translation key |
| --- | --- |
| `validation_error` | `errors.validation_error` |
| `conflict` | `errors.conflict` |
| `already_resolved` | `errors.already_resolved` |
| `upstream_failure` | `errors.upstream_failure` |
| `upstream_timeout` | `errors.upstream_timeout` |
| `upstream_outcome_unknown` | `errors.upstream_outcome_unknown` |
| `invalid_request` | `errors.invalid_request` |
| `invalid_edit` | `errors.invalid_edit` |
| `invalid_csrf` | `errors.invalid_csrf` |
| `feature_disabled` | `errors.feature_disabled` |
| `read_only_mode` | `errors.read_only_mode` |
| `network_timeout` (client-side) | `errors.network_timeout` |
| `network_error` (client-side) | `errors.network_error` |
| `unknown` (client-side) | `errors.unknown` |

The canonical backend mapping is `EDIT_ERROR_TRANSLATION_KEYS` in
`services/edit_service.py` (re-exported by `services/task_edit_service.py`).

## Field validation codes

Backend validation responses include `fieldErrors` (human-readable API text
for non-UI clients) and `fieldErrorCodes` keyed by field name. The editor only
uses `fieldErrorCodes`, or maps documented legacy `fieldErrors` messages to
these keys; unknown server values fall back to `field_errors.fallback_labeled`.

| Backend field code | Translation key |
| --- | --- |
| `label_required` | `field_errors.label_required` |
| `label_invalid` | `field_errors.label_invalid` |
| `action_required` | `field_errors.action_required` |
| `action_invalid` | `field_errors.action_invalid` |
| `hint_invalid` | `field_errors.hint_invalid` |
| `genre_required` | `field_errors.genre_required` |
| `language_invalid` | `field_errors.language_invalid` |
| `statement_required` | `field_errors.statement_required` |
| `qid_invalid` | `field_errors.qid_invalid` |
| `task_type_invalid` | `field_errors.task_type_invalid` |
| `request_invalid` | `field_errors.request_invalid` |
| `changes_invalid` | `field_errors.changes_invalid` |
| `expected_label_invalid` | `field_errors.expected_label_invalid` |
| `topic_invalid` | `field_errors.topic_invalid` |
| `property_invalid` | `field_errors.property_invalid` |
| `task_type_not_applicable` | `field_errors.task_type_not_applicable` |

The canonical backend mapping is `EDIT_FIELD_ERROR_TRANSLATION_KEYS`.

## Success and action messages

Each implemented task type has a `success.<taskType>` key with a `{qid}`
placeholder (for example `success.missing_birthdate`). The conflict alert's
reload action uses `actions.reload`. Client-side required-field validation uses
the corresponding `field_errors.*` key.

## Fallback chain

`ScoutI18n.t(key, params, fallback)` resolves messages in this order:

1. Active locale catalog (explicit `setLocale()` value, otherwise `<html lang>`).
2. Base language catalog when the active locale includes a region subtag.
3. Default English catalog loaded from `static/locales/en.json`.
4. Explicit caller fallback string when provided (never raw server text).
5. Localized `errors.fallback` / generic safe message:
   `"Something went wrong. Please try again."`

If a locale catalog is missing or only partially translated, untranslated keys
fall back to English; if a key is missing everywhere, a safe fallback message is
shown and raw server error text is never inserted into the DOM.

## Verification

- `tests/test_inline_edit_localization.py` checks that every documented error
  code and field code has an English translation key, validates fallback and
  interpolation behavior, verifies templates inject the catalog, and confirms
  route responses expose the documented codes.
- `tests/test_browser_smoke.py::test_browser_smoke_inline_edit_localization`
  verifies locale switching, partial/missing translation fallback, localized
  validation/conflict/upstream/success UI text, and that raw server error strings
  are not displayed.
