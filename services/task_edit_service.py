"""Security checks, validation, and outcomes for inline task edit requests."""

import re
import secrets
from collections.abc import Mapping
from typing import Any, Optional

from flask import session

from database.db import ensure_schema, get_connection
from services.feature_flags import inline_editing_enabled, read_only_mode
from services.property_catalog import property_task_types

CSRF_SESSION_KEY = "inline_edit_csrf"
QID_PATTERN = re.compile(r"^Q\d{1,19}$")
TASK_TYPE_PATTERN = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
LANGUAGE_CODE_PATTERN = re.compile(r"^[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*$")

SUPPORTED_TASK_TYPES = tuple(property_task_types())


class InlineEditError(Exception):
    """Base error mapped to a structured inline-edit API response."""

    status_code = 400
    code = "invalid_edit"

    def __init__(self, message, field_errors=None):
        super().__init__(message)
        self.message = message
        self.field_errors = dict(field_errors or {})


class InlineEditValidationError(InlineEditError, ValueError):
    """Validation failure with optional per-field messages."""

    status_code = 400
    code = "validation_error"


class InlineEditConflictError(InlineEditError):
    """The task changed since the client loaded it."""

    status_code = 409
    code = "conflict"


class InlineEditAlreadyResolvedError(InlineEditError):
    """The task has already been resolved in the cache."""

    status_code = 409
    code = "already_resolved"


class InlineEditUpstreamError(InlineEditError):
    """An upstream dependency failed while applying the edit."""

    status_code = 502
    code = "upstream_failure"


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


def _shape_error(field: str, message: str) -> InlineEditValidationError:
    return InlineEditValidationError(message, field_errors={field: message})


def _validate_text_field(
    changes: Mapping[str, Any],
    field: str,
    label: str,
    errors: dict[str, str],
    *,
    required: bool,
) -> Optional[str]:
    value = changes.get(field)
    if value is None:
        if required:
            errors[field] = f"{label} is required."
        return None
    if not isinstance(value, str):
        errors[field] = f"{label} must be text."
        return None
    normalized = value.strip()
    if required and not normalized:
        errors[field] = f"{label} is required."
        return None
    return normalized


def _validate_task_changes(
    task_type: str,
    changes: Mapping[str, Any],
) -> dict[str, Any]:
    errors: dict[str, str] = {}
    normalized: dict[str, Any] = dict(changes)

    normalized["label"] = _validate_text_field(
        changes,
        "label",
        "Task label",
        errors,
        required=True,
    )
    normalized["action"] = _validate_text_field(
        changes,
        "action",
        "What to do",
        errors,
        required=True,
    )
    normalized["hint"] = _validate_text_field(
        changes,
        "hint",
        "Where to look",
        errors,
        required=False,
    )

    if task_type == "missing_genre":
        genre = changes.get("genre")
        if not isinstance(genre, str) or not genre.strip():
            errors["genre"] = "Enter one genre value."
        elif "genres" in changes:
            errors["genre"] = "Enter one genre value."
        else:
            normalized["genre"] = genre.strip()
    elif task_type == "missing_description":
        language = changes.get("language")
        if language is None:
            normalized["language"] = None
        elif (
            not isinstance(language, str)
            or not LANGUAGE_CODE_PATTERN.fullmatch(language.strip())
        ):
            errors["language"] = "Choose a valid description language."
        else:
            normalized["language"] = language.strip()
    elif task_type == "missing_reference":
        statement = changes.get("statement")
        if not isinstance(statement, str) or not statement.strip():
            errors["statement"] = "Select a statement to reference."
        else:
            normalized["statement"] = statement.strip()

    if errors:
        raise InlineEditValidationError(
            "Please fix the highlighted fields.",
            field_errors=errors,
        )
    return normalized


def validate_inline_edit_request(payload: Any) -> dict[str, Any]:
    """Validate an inline edit JSON request, including task-type rules."""
    if not isinstance(payload, Mapping):
        raise _shape_error("request", "Invalid edit request.")

    qid = payload.get("qid")
    if not isinstance(qid, str) or not QID_PATTERN.fullmatch(qid.strip()):
        raise _shape_error("qid", "Invalid qid.")

    task_type = payload.get("taskType")
    if (
        not isinstance(task_type, str)
        or not TASK_TYPE_PATTERN.fullmatch(task_type.strip())
    ):
        raise _shape_error("taskType", "Invalid taskType.")
    task_type = task_type.strip()

    changes = payload.get("changes", {})
    if changes is None:
        changes = {}
    if not isinstance(changes, Mapping):
        raise _shape_error("changes", "Invalid edit changes.")

    expected_label = payload.get("expectedLabel")
    if expected_label is not None and not isinstance(expected_label, str):
        raise _shape_error("expectedLabel", "Invalid expected label.")

    return {
        "qid": qid.strip(),
        "taskType": task_type,
        "changes": _validate_task_changes(task_type, changes),
        "expectedLabel": expected_label,
    }


def _load_cached_task_row(qid: str, task_type: str):
    ensure_schema()
    conn = get_connection()
    try:
        return conn.execute(
            """
            SELECT id, label, action, language, resolved_at
            FROM tasks
            WHERE qid = ? AND task_type = ?
            """,
            (qid, task_type),
        ).fetchone()
    finally:
        conn.close()


def apply_inline_edit(
    edit: Mapping[str, Any],
    expected_label: Optional[str] = None,
) -> dict[str, str]:
    """Apply a validated edit to the cached task or report a conflict."""
    row = _load_cached_task_row(edit["qid"], edit["taskType"])
    if row is not None:
        if row["resolved_at"]:
            raise InlineEditAlreadyResolvedError(
                "This task has already been resolved."
            )
        if expected_label is not None and row["label"] != expected_label:
            raise InlineEditConflictError(
                "This task changed since you opened it. Review the latest "
                "values and try again."
            )
        changes = edit["changes"]
        conn = get_connection()
        try:
            with conn:
                conn.execute(
                    """
                    UPDATE tasks
                    SET label = ?, action = ?
                    WHERE id = ?
                    """,
                    (changes["label"], changes["action"], row["id"]),
                )
                if (
                    edit["taskType"] == "missing_description"
                    and isinstance(changes.get("language"), str)
                ):
                    conn.execute(
                        "UPDATE tasks SET language = ? WHERE id = ?",
                        (changes["language"], row["id"]),
                    )
        except Exception as exc:
            raise InlineEditUpstreamError(
                "Could not save changes right now. Please try again."
            ) from exc
        finally:
            conn.close()

    return {
        "status": "saved",
        "qid": edit["qid"],
        "taskType": edit["taskType"],
    }
