"""Security checks, validation, and outcomes for inline task edit requests."""

import copy
import re
import secrets
from collections.abc import Mapping
from typing import Any, Optional, Protocol, runtime_checkable

from flask import session

from database.db import ensure_schema, get_connection
from services.feature_flags import inline_editing_enabled, read_only_mode
from services.property_catalog import property_task_types

CSRF_SESSION_KEY = "inline_edit_csrf"
QID_PATTERN = re.compile(r"^Q\d{1,19}$")
TASK_TYPE_PATTERN = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
LANGUAGE_CODE_PATTERN = re.compile(r"^[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*$")

SUPPORTED_TASK_TYPES = tuple(property_task_types())

OUTCOME_NOT_APPLIED = "not_applied"
OUTCOME_UNKNOWN = "unknown"

# Documented edit error codes and the English translation keys that frontend
# clients use instead of displaying raw server messages.
EDIT_ERROR_TRANSLATION_KEYS = {
    "validation_error": "errors.validation_error",
    "conflict": "errors.conflict",
    "already_resolved": "errors.already_resolved",
    "upstream_failure": "errors.upstream_failure",
    "upstream_timeout": "errors.upstream_timeout",
    "upstream_outcome_unknown": "errors.upstream_outcome_unknown",
    "invalid_request": "errors.invalid_request",
    "invalid_edit": "errors.invalid_edit",
    "invalid_csrf": "errors.invalid_csrf",
    "feature_disabled": "errors.feature_disabled",
    "read_only_mode": "errors.read_only_mode",
    "network_timeout": "errors.network_timeout",
    "network_error": "errors.network_error",
    "unknown": "errors.unknown",
}
EDIT_ERROR_CODES = frozenset(EDIT_ERROR_TRANSLATION_KEYS)

EDIT_FIELD_ERROR_TRANSLATION_KEYS = {
    "label_required": "field_errors.label_required",
    "label_invalid": "field_errors.label_invalid",
    "action_required": "field_errors.action_required",
    "action_invalid": "field_errors.action_invalid",
    "hint_invalid": "field_errors.hint_invalid",
    "genre_required": "field_errors.genre_required",
    "language_invalid": "field_errors.language_invalid",
    "statement_required": "field_errors.statement_required",
    "qid_invalid": "field_errors.qid_invalid",
    "task_type_invalid": "field_errors.task_type_invalid",
    "request_invalid": "field_errors.request_invalid",
    "changes_invalid": "field_errors.changes_invalid",
    "expected_label_invalid": "field_errors.expected_label_invalid",
    "invalid_edit": "field_errors.request_invalid",
}
EDIT_FIELD_ERROR_CODES = frozenset(EDIT_FIELD_ERROR_TRANSLATION_KEYS)


class InlineEditError(Exception):
    """Base error mapped to a structured inline-edit API response."""

    status_code = 400
    code = "invalid_edit"
    outcome = OUTCOME_NOT_APPLIED
    retryable = False

    def __init__(
        self,
        message,
        field_errors=None,
        field_error_codes=None,
        outcome=None,
        retryable=None,
    ):
        super().__init__(message)
        self.message = message
        self.field_errors = dict(field_errors or {})
        self.field_error_codes = dict(field_error_codes or {})
        if outcome is not None:
            self.outcome = outcome
        if retryable is not None:
            self.retryable = retryable


class InlineEditValidationError(InlineEditError, ValueError):
    """Validation failure with optional per-field messages."""

    status_code = 400
    code = "validation_error"
    outcome = OUTCOME_NOT_APPLIED
    retryable = True


class InlineEditConflictError(InlineEditError):
    """The task changed since the client loaded it."""

    status_code = 409
    code = "conflict"
    outcome = OUTCOME_NOT_APPLIED
    retryable = False


class InlineEditAlreadyResolvedError(InlineEditError):
    """The task has already been resolved in the cache."""

    status_code = 409
    code = "already_resolved"
    outcome = OUTCOME_NOT_APPLIED
    retryable = False


class InlineEditUpstreamError(InlineEditError):
    """A confirmed pre-write upstream failure; no edit was applied."""

    status_code = 502
    code = "upstream_failure"
    outcome = OUTCOME_NOT_APPLIED
    retryable = True


class InlineEditUpstreamTimeoutError(InlineEditError):
    """A timeout occurred where the write outcome cannot be confirmed."""

    status_code = 504
    code = "upstream_timeout"
    outcome = OUTCOME_UNKNOWN
    retryable = False


class InlineEditOutcomeUnknownError(InlineEditError):
    """An upstream error occurred where the write may have been applied."""

    status_code = 502
    code = "upstream_outcome_unknown"
    outcome = OUTCOME_UNKNOWN
    retryable = False


@runtime_checkable
class TaskEditService(Protocol):
    """Interface between the inline-edit route and the edit backend."""

    def apply_inline_edit(
        self,
        edit: Mapping[str, Any],
        expected_label: Optional[str] = None,
    ) -> Mapping[str, Any]:
        """Apply a validated edit and return its canonical result."""
        ...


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


def inline_edit_write_error_response() -> Optional[tuple[int, str, str]]:
    """Return status, message, and code when inline edit writes are disabled."""
    if not inline_editing_enabled():
        return 403, "Inline editing is disabled.", "feature_disabled"
    if read_only_mode():
        return (
            403,
            "Scout is in read-only mode; inline edits are disabled.",
            "read_only_mode",
        )
    return None


def inline_edit_write_error() -> Optional[tuple[int, str]]:
    """Return an error status/message when inline edit writes are disabled."""
    response = inline_edit_write_error_response()
    return None if response is None else response[:2]


def _shape_error(
    field: str,
    message: str,
    code: str,
) -> InlineEditValidationError:
    return InlineEditValidationError(
        message,
        field_errors={field: message},
        field_error_codes={field: code},
    )


def _validate_text_field(
    changes: Mapping[str, Any],
    field: str,
    label: str,
    errors: dict[str, str],
    error_codes: dict[str, str],
    *,
    required: bool,
    required_code: str,
    invalid_code: str,
) -> Optional[str]:
    value = changes.get(field)
    if value is None:
        if required:
            errors[field] = f"{label} is required."
            error_codes[field] = required_code
        return None
    if not isinstance(value, str):
        errors[field] = f"{label} must be text."
        error_codes[field] = invalid_code
        return None
    normalized = value.strip()
    if required and not normalized:
        errors[field] = f"{label} is required."
        error_codes[field] = required_code
        return None
    return normalized


def _validate_task_changes(
    task_type: str,
    changes: Mapping[str, Any],
) -> dict[str, Any]:
    errors: dict[str, str] = {}
    error_codes: dict[str, str] = {}
    normalized: dict[str, Any] = dict(changes)

    normalized["label"] = _validate_text_field(
        changes,
        "label",
        "Task label",
        errors,
        error_codes,
        required=True,
        required_code="label_required",
        invalid_code="label_invalid",
    )
    normalized["action"] = _validate_text_field(
        changes,
        "action",
        "What to do",
        errors,
        error_codes,
        required=True,
        required_code="action_required",
        invalid_code="action_invalid",
    )
    normalized["hint"] = _validate_text_field(
        changes,
        "hint",
        "Where to look",
        errors,
        error_codes,
        required=False,
        required_code="",
        invalid_code="hint_invalid",
    )

    if task_type == "missing_genre":
        genre = changes.get("genre")
        if not isinstance(genre, str) or not genre.strip():
            errors["genre"] = "Enter one genre value."
            error_codes["genre"] = "genre_required"
        elif "genres" in changes:
            errors["genre"] = "Enter one genre value."
            error_codes["genre"] = "genre_required"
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
            error_codes["language"] = "language_invalid"
        else:
            normalized["language"] = language.strip()
    elif task_type == "missing_reference":
        statement = changes.get("statement")
        if not isinstance(statement, str) or not statement.strip():
            errors["statement"] = "Select a statement to reference."
            error_codes["statement"] = "statement_required"
        else:
            normalized["statement"] = statement.strip()

    if errors:
        raise InlineEditValidationError(
            "Please fix the highlighted fields.",
            field_errors=errors,
            field_error_codes=error_codes,
        )
    return normalized


def validate_inline_edit_request(payload: Any) -> dict[str, Any]:
    """Validate an inline edit JSON request, including task-type rules."""
    if not isinstance(payload, Mapping):
        raise _shape_error(
            "request",
            "Invalid edit request.",
            "request_invalid",
        )

    qid = payload.get("qid")
    if not isinstance(qid, str) or not QID_PATTERN.fullmatch(qid.strip()):
        raise _shape_error("qid", "Invalid qid.", "qid_invalid")

    task_type = payload.get("taskType")
    if (
        not isinstance(task_type, str)
        or not TASK_TYPE_PATTERN.fullmatch(task_type.strip())
    ):
        raise _shape_error(
            "taskType",
            "Invalid taskType.",
            "task_type_invalid",
        )
    task_type = task_type.strip()
    if task_type not in property_task_types():
        raise _shape_error(
            "taskType",
            "Invalid taskType.",
            "task_type_invalid",
        )

    changes = payload.get("changes", {})
    if changes is None:
        changes = {}
    if not isinstance(changes, Mapping):
        raise _shape_error(
            "changes",
            "Invalid edit changes.",
            "changes_invalid",
        )

    expected_label = payload.get("expectedLabel")
    if expected_label is not None and not isinstance(expected_label, str):
        raise _shape_error(
            "expectedLabel",
            "Invalid expected label.",
            "expected_label_invalid",
        )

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
    try:
        row = _load_cached_task_row(edit["qid"], edit["taskType"])
    except Exception as exc:
        # Loading state happens before any write is attempted.
        raise InlineEditUpstreamError(
            "Could not save changes right now. Please try again."
        ) from exc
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
        try:
            conn = get_connection()
        except TimeoutError as exc:
            raise InlineEditUpstreamTimeoutError(
                "The save request timed out before it could be confirmed."
            ) from exc
        except Exception as exc:
            raise InlineEditUpstreamError(
                "Could not save changes right now. Please try again."
            ) from exc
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
            message = str(exc).lower()
            if isinstance(exc, TimeoutError) or (
                "timeout" in message or "locked" in message
            ):
                raise InlineEditUpstreamTimeoutError(
                    "The save request timed out before it could be confirmed."
                ) from exc
            # A failure during the write may have committed part of the edit.
            raise InlineEditOutcomeUnknownError(
                "Could not confirm whether your changes were saved."
            ) from exc
        finally:
            conn.close()

    return {
        "status": "saved",
        "qid": edit["qid"],
        "taskType": edit["taskType"],
    }


class DatabaseTaskEditService:
    """Service adapter backed by the application's SQLite task cache."""

    def apply_inline_edit(
        self,
        edit: Mapping[str, Any],
        expected_label: Optional[str] = None,
    ) -> Mapping[str, Any]:
        return apply_inline_edit(edit, expected_label=expected_label)

    apply_edit = apply_inline_edit


class FakeTaskEditService:
    """In-memory edit service double for Flask route tests."""

    def __init__(
        self,
        result: Optional[Mapping[str, Any]] = None,
        error: Optional[BaseException] = None,
    ):
        self.result = copy.deepcopy(result)
        self.error = error
        self.calls: list[dict[str, Any]] = []

    def apply_inline_edit(
        self,
        edit: Mapping[str, Any],
        expected_label: Optional[str] = None,
    ) -> Any:
        self.calls.append({
            "edit": copy.deepcopy(dict(edit)),
            "expected_label": expected_label,
        })
        if self.error is not None:
            raise self.error
        if self.result is not None:
            return copy.deepcopy(self.result)
        return {
            "status": "saved",
            "qid": edit["qid"],
            "taskType": edit["taskType"],
        }

    apply_edit = apply_inline_edit

    def clear(self) -> None:
        self.calls.clear()


def _accepts_edit_service(service: Any) -> bool:
    if callable(service):
        return True
    return any(
        callable(getattr(service, name, None))
        for name in ("apply_inline_edit", "apply_edit", "apply")
    )


def get_task_edit_service() -> TaskEditService:
    """Return the process-wide service used by the edit route."""
    return _task_edit_service


def set_task_edit_service(service: Optional[Any]) -> TaskEditService:
    """Replace the process-wide edit service and return the previous one.

    Passing ``None`` restores the default database-backed service.
    """
    global _task_edit_service
    previous = _task_edit_service
    if service is None:
        _task_edit_service = DatabaseTaskEditService()
    elif not _accepts_edit_service(service):
        raise TypeError(
            "Task edit service must provide an "
            "apply_inline_edit(edit, expected_label=None) method."
        )
    else:
        _task_edit_service = service
    return previous


def reset_task_edit_service() -> None:
    set_task_edit_service(None)


_task_edit_service: TaskEditService = DatabaseTaskEditService()
