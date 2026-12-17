"""Security checks and validation for inline task edit requests."""

import re
import secrets
from collections.abc import Mapping
from typing import Any, Optional

from flask import session

from services.feature_flags import inline_editing_enabled, read_only_mode
from services.date_validation import InvalidDateError, validate_missing_birthdate_changes

CSRF_SESSION_KEY = "inline_edit_csrf"
QID_PATTERN = re.compile(r"^Q\d{1,19}$")
TASK_TYPE_PATTERN = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


def inline_edit_csrf_token() -> str:
    """Return the session-bound CSRF token used by inline edit requests."""
    token = session.get(CSRF_SESSION_KEY)
    if not isinstance(token, str) or not token:
        token = secrets.token_urlsafe(32)
        session[CSRF_SESSION_KEY] = token
    return token


def validate_inline_edit_csrf_token(submitted_token: Any) -> bool:
    """Return whether a submitted token matches the session CSRF token."""
    expected = session.get(CSRF_SESSION_KEY, "")
    if not isinstance(submitted_token, str) or not isinstance(expected, str):
        return False
    if not submitted_token or not expected:
        return False
    return secrets.compare_digest(submitted_token, expected)


def inline_edit_write_error() -> Optional[tuple[int, str]]:
    """Return an error status/message when inline edit writes are disabled."""
    if not inline_editing_enabled():
        return 403, "Inline editing is disabled."
    if read_only_mode():
        return 403, "Scout is in read-only mode; inline edits are disabled."
    return None


def validate_inline_edit_request(payload: Any) -> dict[str, Any]:
    """Validate the basic shape of an inline edit JSON request."""
    if not isinstance(payload, Mapping):
        raise ValueError("Invalid edit request.")
    qid = payload.get("qid")
    if not isinstance(qid, str) or not QID_PATTERN.fullmatch(qid.strip()):
        raise ValueError("Invalid qid.")
    task_type = payload.get("taskType")
    if (
        not isinstance(task_type, str)
        or not TASK_TYPE_PATTERN.fullmatch(task_type.strip())
    ):
        raise ValueError("Invalid taskType.")
    changes = payload.get("changes", {})
    if changes is None:
        changes = {}
    if not isinstance(changes, Mapping):
        raise ValueError("Invalid edit changes.")

    # Validate date for missing_birthdate task type
    if task_type == "missing_birthdate":
        try:
            date_result = validate_missing_birthdate_changes(changes)
        except InvalidDateError as exc:
            raise ValueError(str(exc))
        if date_result is not None:
            # Attach validated date info to changes for downstream use
            changes["_validated_date"] = date_result

    return {
        "qid": qid.strip(),
        "taskType": task_type.strip(),
        "changes": dict(changes),
    }
