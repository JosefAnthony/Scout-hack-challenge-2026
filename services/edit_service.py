"""Flask-free models and service interface for inline task edits.

This module owns the inline-edit domain used by the task routes:

* request models for every supported task type,
* structured result and error response models,
* validation and canonical edit payload building,
* an injectable :class:`TaskEditService` protocol with database-backed and
  in-memory fake implementations, and
* helpers for executing an edit through an injected service.

Flask request parsing, session CSRF checks, OAuth, and write-permission
configuration deliberately live outside this module.
"""

from __future__ import annotations

import builtins
import copy
import inspect
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import (
    Any,
    ClassVar,
    Generic,
    Optional,
    Protocol,
    TypeVar,
    runtime_checkable,
)

from database.db import ensure_schema, get_connection
from services.reference_mapping import (
    ReferenceEditorModel,
    ReferenceMappingError,
    build_reference,
    build_reference_snak_list,
    build_reference_snaks,
    build_reference_url_snak,
    build_retrieval_date_snak,
    build_source_title_snak,
    build_wikibase_reference,
    build_wikibase_time_value,
    parse_reference_model,
)
from services.property_catalog import (
    PropertyDef,
    get_property,
    get_topic,
    implemented_properties,
    is_property_implemented,
    property_task_types,
    validate_selection,
)

QID_PATTERN = re.compile(r"^Q[1-9]\d{0,18}$")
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
    "topic_invalid": "field_errors.topic_invalid",
    "property_invalid": "field_errors.property_invalid",
    "task_type_not_applicable": "field_errors.task_type_not_applicable",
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

    def to_response(self) -> "EditErrorResponse":
        """Return a structured error response model."""
        return EditErrorResponse(
            status_code=self.status_code,
            error=self.message,
            code=self.code,
            outcome=self.outcome,
            retryable=self.retryable,
            field_errors=dict(self.field_errors),
            field_error_codes=dict(self.field_error_codes),
        )

    def to_dict(self) -> dict[str, Any]:
        """Return the JSON response body for this error."""
        return self.to_response().to_dict()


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


@dataclass(frozen=True)
class EditChanges:
    """Validated common inline-edit fields for a task."""

    label: str
    action: str
    hint: Optional[str] = None
    extra: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = dict(self.extra)
        payload.update({
            "label": self.label,
            "action": self.action,
            "hint": self.hint,
        })
        return payload


@dataclass(frozen=True)
class GenreEditChanges(EditChanges):
    """Changes for a ``missing_genre`` task (one scalar genre value)."""

    genre: str = ""

    def to_dict(self) -> dict[str, Any]:
        payload = super().to_dict()
        payload["genre"] = self.genre
        return payload


@dataclass(frozen=True)
class DescriptionEditChanges(EditChanges):
    """Changes for a ``missing_description`` task."""

    language: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        payload = super().to_dict()
        payload["language"] = self.language
        return payload


@dataclass(frozen=True)
class ReferenceEditChanges(EditChanges):
    """Changes for a ``missing_reference`` task."""

    statement: str = ""

    def to_dict(self) -> dict[str, Any]:
        payload = super().to_dict()
        payload["statement"] = self.statement
        return payload


ChangesT = TypeVar("ChangesT", bound=EditChanges)


@dataclass(frozen=True)
class InlineEditRequest(Generic[ChangesT]):
    """Validated inline-edit request shared by every supported task type."""

    qid: str
    changes: ChangesT
    expected_label: Optional[str] = None
    topic: Optional[str] = None
    property: Optional[str] = None
    task_type: ClassVar[str] = ""
    warning: Optional[str] = None

    @builtins.property
    def taskType(self) -> str:
        """Camel-case alias matching the API field name."""
        return self.task_type

    def to_edit_payload(self) -> dict[str, Any]:
        """Return the canonical payload consumed by edit services."""
        payload = {
            "qid": self.qid,
            "taskType": self.task_type,
            "changes": self.changes.to_dict(),
            "expectedLabel": self.expected_label,
        }
        if self.topic is not None:
            payload["topic"] = self.topic
        if self.property is not None:
            payload["property"] = self.property
        return payload

    def to_dict(self) -> dict[str, Any]:
        return self.to_edit_payload()


@dataclass(frozen=True)
class MissingBirthdateEditRequest(InlineEditRequest[EditChanges]):
    """Request model for the ``missing_birthdate`` task type."""

    task_type: ClassVar[str] = "missing_birthdate"


@dataclass(frozen=True)
class MissingGenreEditRequest(InlineEditRequest[GenreEditChanges]):
    """Request model for the ``missing_genre`` task type."""

    task_type: ClassVar[str] = "missing_genre"


@dataclass(frozen=True)
class MissingDescriptionEditRequest(
    InlineEditRequest[DescriptionEditChanges]
):
    """Request model for the ``missing_description`` task type."""

    task_type: ClassVar[str] = "missing_description"


@dataclass(frozen=True)
class MissingReferenceEditRequest(InlineEditRequest[ReferenceEditChanges]):
    """Request model for the ``missing_reference`` task type."""

    task_type: ClassVar[str] = "missing_reference"


@dataclass(frozen=True)
class MissingOfficialWebsiteEditRequest(InlineEditRequest[EditChanges]):
    """Request model for the ``missing_official_website`` task type."""

    task_type: ClassVar[str] = "missing_official_website"


@dataclass(frozen=True)
class MissingPlaceOfBirthEditRequest(InlineEditRequest[EditChanges]):
    """Request model for the ``missing_place_of_birth`` task type."""

    task_type: ClassVar[str] = "missing_place_of_birth"


REQUEST_MODEL_BY_TASK_TYPE: dict[str, type[InlineEditRequest[Any]]] = {
    "missing_birthdate": MissingBirthdateEditRequest,
    "missing_genre": MissingGenreEditRequest,
    "missing_description": MissingDescriptionEditRequest,
    "missing_reference": MissingReferenceEditRequest,
    "missing_official_website": MissingOfficialWebsiteEditRequest,
    "missing_place_of_birth": MissingPlaceOfBirthEditRequest,
}


@dataclass(frozen=True)
class EditResult:
    """Structured result returned after a validated edit is handled."""

    status: str = "saved"
    qid: str = ""
    task_type: str = ""

    @property
    def taskType(self) -> str:
        """Camel-case alias matching the API/result field name."""
        return self.task_type

    def to_dict(self) -> dict[str, str]:
        return {
            "status": self.status,
            "qid": self.qid,
            "taskType": self.task_type,
        }


@dataclass(frozen=True)
class EditErrorResponse:
    """Structured error response returned for failed edit requests."""

    status_code: int
    error: str
    code: str
    outcome: str = OUTCOME_NOT_APPLIED
    retryable: bool = False
    field_errors: Mapping[str, str] = field(default_factory=dict)
    field_error_codes: Mapping[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        body: dict[str, Any] = {
            "error": self.error,
            "code": self.code,
            "outcome": self.outcome,
            "retryable": self.retryable,
        }
        if self.field_errors:
            body["fieldErrors"] = dict(self.field_errors)
        if self.field_error_codes:
            body["fieldErrorCodes"] = dict(self.field_error_codes)
        return body


@dataclass(frozen=True)
class EditResponse:
    """HTTP-independent response envelope for an edit request."""

    status_code: int
    body: Mapping[str, Any]

    @classmethod
    def success(cls, result: EditResult) -> "EditResponse":
        return cls(status_code=200, body=result.to_dict())

    @classmethod
    def failure(cls, error: InlineEditError) -> "EditResponse":
        response = error.to_response()
        return cls(
            status_code=response.status_code,
            body=response.to_dict(),
        )

    def to_dict(self) -> dict[str, Any]:
        return dict(self.body)


@runtime_checkable
class TaskEditService(Protocol):
    """Interface between the inline-edit caller and the edit backend."""

    def apply_inline_edit(
        self,
        edit: Mapping[str, Any],
        expected_label: Optional[str] = None,
    ) -> Any:
        """Apply a validated edit and return a result mapping or model."""
        ...


EditService = TaskEditService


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
) -> EditChanges:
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

    handled_fields = {"label", "action", "hint"}
    if task_type == "missing_genre":
        handled_fields.add("genre")
    elif task_type == "missing_description":
        handled_fields.add("language")
    elif task_type == "missing_reference":
        handled_fields.add("statement")
    extras = {
        key: value
        for key, value in normalized.items()
        if key not in handled_fields
    }

    if task_type == "missing_genre":
        return GenreEditChanges(
            label=normalized["label"],
            action=normalized["action"],
            hint=normalized["hint"],
            extra=extras,
            genre=normalized["genre"],
        )
    if task_type == "missing_description":
        return DescriptionEditChanges(
            label=normalized["label"],
            action=normalized["action"],
            hint=normalized["hint"],
            extra=extras,
            language=normalized["language"],
        )
    if task_type == "missing_reference":
        return ReferenceEditChanges(
            label=normalized["label"],
            action=normalized["action"],
            hint=normalized["hint"],
            extra=extras,
            statement=normalized["statement"],
        )
    return EditChanges(
        label=normalized["label"],
        action=normalized["action"],
        hint=normalized["hint"],
        extra=extras,
    )


def _property_matches(requested: str, property_def: PropertyDef) -> bool:
    candidate = requested.strip().casefold()
    identifiers = {
        str(property_def.property_id or "").casefold(),
        property_def.display_label.casefold(),
        property_def.label.casefold(),
    }
    identifiers.discard("")
    return candidate in identifiers


def _validate_requested_topic(
    task_type: str,
    payload: Mapping[str, Any],
) -> Optional[str]:
    raw_topic = payload.get("topic")
    if raw_topic is None:
        return None
    if not isinstance(raw_topic, str) or not raw_topic.strip():
        raise _shape_error("topic", "Invalid topic.", "topic_invalid")
    topic = raw_topic.strip()
    try:
        validate_selection(topic, task_type)
    except ValueError as exc:
        message = str(exc)
        if topic != "all" and get_topic(topic) is None:
            raise _shape_error("topic", message, "topic_invalid") from exc
        raise _shape_error(
            "taskType",
            message,
            "task_type_not_applicable",
        ) from exc
    return topic


def _validate_requested_property(
    task_type: str,
    payload: Mapping[str, Any],
) -> Optional[str]:
    raw_property = payload.get("property")
    if raw_property is None:
        raw_property = payload.get("propertyId")
    if raw_property is None:
        raw_property = payload.get("property_id")
    if raw_property is None:
        return None
    if not isinstance(raw_property, str) or not raw_property.strip():
        raise _shape_error("property", "Invalid property.", "property_invalid")
    requested = raw_property.strip()
    expected = get_property(task_type)
    if expected is not None and _property_matches(requested, expected):
        return requested
    if any(
        _property_matches(requested, prop)
        for prop in implemented_properties()
    ):
        raise _shape_error(
            "taskType",
            f"Task type '{task_type}' does not apply to property "
            f"'{requested}'.",
            "task_type_not_applicable",
        )
    raise _shape_error("property", "Invalid property.", "property_invalid")


def parse_inline_edit_request(payload: Any) -> InlineEditRequest[Any]:
    """Validate an inline-edit payload and return its typed request model."""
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
    if (
        get_property(task_type) is None
        or not is_property_implemented(task_type)
        or task_type not in property_task_types()
        or task_type not in REQUEST_MODEL_BY_TASK_TYPE
    ):
        raise _shape_error(
            "taskType",
            "Invalid taskType.",
            "task_type_invalid",
        )

    topic = _validate_requested_topic(task_type, payload)
    requested_property = _validate_requested_property(task_type, payload)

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

    validated_changes = _validate_task_changes(task_type, changes)
    model_class = REQUEST_MODEL_BY_TASK_TYPE[task_type]
    return model_class(
        qid=qid.strip(),
        changes=validated_changes,
        expected_label=expected_label,
        topic=topic,
        property=requested_property,
    )


def build_edit_payload(request: Any) -> dict[str, Any]:
    """Build the canonical service edit payload from a request or JSON dict."""
    if isinstance(request, InlineEditRequest):
        return request.to_edit_payload()
    if isinstance(request, Mapping):
        return parse_inline_edit_request(request).to_edit_payload()
    raise TypeError(
        "build_edit_payload expects an InlineEditRequest or request mapping."
    )


def validate_inline_edit_request(payload: Any) -> dict[str, Any]:
    """Validate an inline edit JSON request and return its canonical payload."""
    return build_edit_payload(parse_inline_edit_request(payload))


def normalize_edit_result(
    result: Any,
    *,
    qid: str,
    task_type: str,
) -> EditResult:
    """Normalize a service result mapping/object into an :class:`EditResult`."""
    status = "saved"
    resolved_qid = str(qid)
    resolved_task_type = str(task_type)

    if isinstance(result, Mapping):
        raw_status = result.get("status")
        raw_qid = result.get("qid")
        raw_task_type = result.get("taskType")
    elif result is not None:
        raw_status = getattr(result, "status", None)
        raw_qid = getattr(result, "qid", None)
        raw_task_type = getattr(result, "taskType", None)
        if raw_task_type is None:
            raw_task_type = getattr(result, "task_type", None)
    else:
        raw_status = raw_qid = raw_task_type = None

    if isinstance(raw_status, str) and raw_status.strip():
        status = raw_status.strip()
    if isinstance(raw_qid, str) and raw_qid.strip():
        resolved_qid = raw_qid.strip()
    if isinstance(raw_task_type, str) and raw_task_type.strip():
        resolved_task_type = raw_task_type.strip()

    return EditResult(
        status=status,
        qid=resolved_qid,
        task_type=resolved_task_type,
    )


def resolve_edit_service_method(service: Any) -> Callable[..., Any]:
    """Return the callable that applies edits for an injected service."""
    for name in (
        "apply_inline_edit",
        "apply_edit",
        "apply",
        "edit_task",
        "edit",
    ):
        method = getattr(service, name, None)
        if callable(method):
            return method
    if callable(service):
        return service
    raise TypeError(
        "Task edit service must provide an "
        "apply_inline_edit(edit, expected_label=None) method."
    )


def invoke_edit_service(service: Any, edit: Mapping[str, Any]) -> Any:
    """Invoke an injected edit service while respecting its signature."""
    method = resolve_edit_service_method(service)
    expected_label = edit.get("expectedLabel")
    try:
        parameters = list(inspect.signature(method).parameters.values())
    except (TypeError, ValueError):
        return method(edit, expected_label=expected_label)

    accepts_expected_label = any(
        parameter.name == "expected_label"
        or parameter.kind is inspect.Parameter.VAR_KEYWORD
        for parameter in parameters
    )
    if accepts_expected_label:
        return method(edit, expected_label=expected_label)

    positional = [
        parameter
        for parameter in parameters
        if parameter.kind in (
            inspect.Parameter.POSITIONAL_ONLY,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
        )
    ]
    if len(positional) >= 2:
        return method(edit, expected_label)
    return method(edit)


def execute_inline_edit(request_or_payload: Any, service: Any) -> EditResult:
    """Validate, build, execute, and normalize one inline edit request."""
    request = (
        request_or_payload
        if isinstance(request_or_payload, InlineEditRequest)
        else parse_inline_edit_request(request_or_payload)
    )
    edit_payload = build_edit_payload(request)
    raw_result = invoke_edit_service(service, edit_payload)
    return normalize_edit_result(
        raw_result,
        qid=request.qid,
        task_type=request.task_type,
    )


execute_edit = execute_inline_edit


def _load_cached_task_row(qid: str, task_type: str) -> Any:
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


def apply_edit_to_task_store(
    edit: Mapping[str, Any],
    expected_label: Optional[str] = None,
    *,
    load_task_row: Optional[Callable[[str, str], Any]] = None,
    get_connection_fn: Optional[Callable[[], Any]] = None,
) -> EditResult:
    """Apply a validated edit to the task cache using injectable storage hooks."""
    loader = load_task_row or _load_cached_task_row
    connection_factory = get_connection_fn or get_connection
    try:
        row = loader(edit["qid"], edit["taskType"])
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
            conn = connection_factory()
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

    return EditResult(
        status="saved",
        qid=str(edit["qid"]),
        task_type=str(edit["taskType"]),
    )


class DatabaseTaskEditService:
    """Service adapter backed by the application's SQLite task cache."""

    def __init__(
        self,
        load_task_row: Optional[Callable[[str, str], Any]] = None,
        get_connection_fn: Optional[Callable[[], Any]] = None,
    ):
        self._load_task_row = load_task_row
        self._get_connection = get_connection_fn

    def apply_inline_edit(
        self,
        edit: Mapping[str, Any],
        expected_label: Optional[str] = None,
    ) -> dict[str, str]:
        return apply_edit_to_task_store(
            edit,
            expected_label=expected_label,
            load_task_row=self._load_task_row,
            get_connection_fn=self._get_connection,
        ).to_dict()

    apply_edit = apply_inline_edit


class FakeTaskEditService:
    """In-memory edit service double for route and integration tests."""

    def __init__(
        self,
        result: Optional[Any] = None,
        error: Optional[BaseException] = None,
    ):
        self.result = copy.deepcopy(result)
        self.error = error
        self.calls: list[dict[str, Any]] = []

    def apply_inline_edit(
        self,
        edit: Any,
        expected_label: Optional[str] = None,
    ) -> Any:
        if isinstance(edit, InlineEditRequest):
            payload = edit.to_edit_payload()
        else:
            payload = dict(edit)
        self.calls.append({
            "edit": copy.deepcopy(payload),
            "expected_label": expected_label,
        })
        if self.error is not None:
            raise self.error
        if self.result is not None:
            return copy.deepcopy(self.result)
        return {
            "status": "saved",
            "qid": payload["qid"],
            "taskType": payload["taskType"],
        }

    apply_edit = apply_inline_edit

    def clear(self) -> None:
        self.calls.clear()


FakeEditService = FakeTaskEditService


def _accepts_edit_service(service: Any) -> bool:
    if callable(service):
        return True
    return any(
        callable(getattr(service, name, None))
        for name in (
            "apply_inline_edit",
            "apply_edit",
            "apply",
            "edit_task",
            "edit",
        )
    )


_default_task_edit_service_factory: Callable[[], Any] = (
    DatabaseTaskEditService
)
_task_edit_service: Any = None


def configure_default_task_edit_service_factory(
    factory: Callable[[], Any],
) -> None:
    """Set the factory used when the process-wide service is reset."""
    global _default_task_edit_service_factory, _task_edit_service
    previous_factory = _default_task_edit_service_factory
    _default_task_edit_service_factory = factory
    if _task_edit_service is None or (
        isinstance(previous_factory, type)
        and isinstance(_task_edit_service, previous_factory)
    ):
        _task_edit_service = factory()


def get_task_edit_service() -> TaskEditService:
    """Return the process-wide service used by the edit route."""
    global _task_edit_service
    if _task_edit_service is None:
        _task_edit_service = _default_task_edit_service_factory()
    return _task_edit_service


def set_task_edit_service(service: Optional[Any]) -> TaskEditService:
    """Replace the process-wide edit service and return the previous one.

    Passing ``None`` restores the default database-backed service.
    """
    global _task_edit_service
    previous = get_task_edit_service()
    if service is None:
        _task_edit_service = _default_task_edit_service_factory()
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


get_edit_service = get_task_edit_service
set_edit_service = set_task_edit_service
reset_edit_service = reset_task_edit_service
