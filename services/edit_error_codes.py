"""Stable error codes for inline editing.

The frontend shows the message ``scout-edit-error-<code>`` (underscores become
hyphens) and never the raw ``error`` text. Every code needs an English message.
"""

INVALID_REQUEST = "invalid_request"
INVALID_QID = "invalid_qid"
INVALID_TASK_TYPE = "invalid_task_type"
INVALID_CHANGES = "invalid_changes"
INVALID_CSRF = "invalid_csrf"
EDITING_DISABLED = "editing_disabled"
READ_ONLY = "read_only"
INVALID_ITEM_ID = "invalid_item_id"
ITEM_NOT_FOUND = "item_not_found"
DATA_UNAVAILABLE = "data_unavailable"
# Reserved for when edits are written to Wikidata; not returned yet.
EDIT_CONFLICT = "edit_conflict"
# Returned with status "already_resolved" and HTTP 200: an outcome, not a failure.
ALREADY_RESOLVED = "already_resolved"

EDIT_ERROR_CODES = (
    INVALID_REQUEST,
    INVALID_QID,
    INVALID_TASK_TYPE,
    INVALID_CHANGES,
    INVALID_CSRF,
    EDITING_DISABLED,
    READ_ONLY,
    INVALID_ITEM_ID,
    ITEM_NOT_FOUND,
    DATA_UNAVAILABLE,
    EDIT_CONFLICT,
    ALREADY_RESOLVED,
)


def message_key(code: str) -> str:
    """Return the translation key for an error code."""
    return "scout-edit-error-" + code.replace("_", "-")
