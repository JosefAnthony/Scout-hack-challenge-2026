# API Edit Error Responses

## Current scope

Scout does not currently provide an internal Wikidata edit-submission endpoint. Task cards direct contributors to Wikidata through external links.

This document describes reusable error-handling infrastructure for a future edit endpoint.

## Response structure

Edit errors use a consistent JSON envelope containing:

- code: stable machine-readable error identifier.
- message_key: localization key for the frontend.
- message: safe English fallback message.

Example: {"error":{"code":"EDIT_CONFLICT","message_key":"errors-edit-conflict","message":"The item has changed. Refresh it and try again."}}

Internal exception details, stack traces, and upstream response bodies must never be exposed to clients.

## Error codes and HTTP statuses

| Error code | HTTP status | Message key |
| --- | ---: | --- |
| VALIDATION_ERROR | 400 | errors-edit-validation |
| EDIT_CONFLICT | 409 | errors-edit-conflict |
| TASK_ALREADY_RESOLVED | 409 | errors-edit-already-resolved |
| UPSTREAM_UNAVAILABLE | 503 | errors-edit-upstream-unavailable |
| UPSTREAM_RATE_LIMITED | 429 | errors-edit-rate-limited |
| INTERNAL_ERROR | 500 | errors-edit-internal |

## Backend usage

Import EditErrorCode and EditServiceError from services.edit_errors. Raise EditServiceError with the appropriate code when an edit operation fails.

The handler is registered in app.py using register_edit_error_handlers(app).

For unexpected failures, log the original exception server-side and return the generic INTERNAL_ERROR. Never expose raw exception messages to clients.

## Localization

English fallback messages are defined in 	translations/en.json. Translator descriptions are defined in 	translations/qqq.json.

The frontend should use message_key with the existing localization system. If a translation is unavailable, it can display the safe message.

When adding an error category, update the definitions, tests, English messages, and translator descriptions together.

