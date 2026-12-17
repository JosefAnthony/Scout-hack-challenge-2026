"""Compatibility facade for inline-edit models and the task-cache service.

The Flask-free request/response models, validation, payload building, service
protocol, and fake service live in :mod:`services.edit_service`. This module
re-exports that API for existing callers and wires the database-backed service
to the application's SQLite task cache.

Legacy session helpers are resolved lazily from
:mod:`services.edit_request_security` so importing this module does not pull in
Flask.
"""

from collections.abc import Mapping
from typing import Any, Optional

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
from services import edit_service as _edit_service_module
from services.edit_service import (
    OUTCOME_NOT_APPLIED,
    OUTCOME_UNKNOWN,
    QID_PATTERN,
    SUPPORTED_TASK_TYPES,
    TASK_TYPE_PATTERN,
    LANGUAGE_CODE_PATTERN,
    EDIT_ERROR_CODES,
    EDIT_ERROR_TRANSLATION_KEYS,
    EDIT_FIELD_ERROR_CODES,
    EDIT_FIELD_ERROR_TRANSLATION_KEYS,
    DescriptionEditChanges,
    EditChanges,
    EditErrorResponse,
    EditResponse,
    EditResult,
    EditService,
    FakeEditService,
    FakeTaskEditService,
    GenreEditChanges,
    InlineEditAlreadyResolvedError,
    InlineEditConflictError,
    InlineEditError,
    InlineEditOutcomeUnknownError,
    InlineEditRequest,
    InlineEditUpstreamError,
    InlineEditUpstreamTimeoutError,
    InlineEditValidationError,
    MissingBirthdateEditRequest,
    MissingDescriptionEditRequest,
    MissingGenreEditRequest,
    MissingOfficialWebsiteEditRequest,
    MissingPlaceOfBirthEditRequest,
    MissingReferenceEditRequest,
    REQUEST_MODEL_BY_TASK_TYPE,
    ReferenceEditChanges,
    TaskEditService,
    _accepts_edit_service,
    apply_edit_to_task_store,
    build_edit_payload,
    execute_edit,
    execute_inline_edit,
    invoke_edit_service,
    normalize_edit_result,
    parse_inline_edit_request,
    resolve_edit_service_method,
    validate_inline_edit_request,
)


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
    result = apply_edit_to_task_store(
        edit,
        expected_label=expected_label,
        load_task_row=_load_cached_task_row,
        get_connection_fn=get_connection,
    )
    return result.to_dict()


class DatabaseTaskEditService:
    """Service adapter backed by the application's SQLite task cache."""

    def apply_inline_edit(
        self,
        edit: Mapping[str, Any],
        expected_label: Optional[str] = None,
    ) -> dict[str, str]:
        return apply_inline_edit(edit, expected_label=expected_label)

    apply_edit = apply_inline_edit


def get_task_edit_service() -> TaskEditService:
    """Return the process-wide service used by the edit route."""
    return _edit_service_module.get_task_edit_service()


def set_task_edit_service(service: Optional[Any]) -> TaskEditService:
    """Replace the process-wide edit service and return the previous one.

    Passing ``None`` restores the default database-backed service.
    """
    return _edit_service_module.set_task_edit_service(service)


def reset_task_edit_service() -> None:
    _edit_service_module.reset_task_edit_service()


get_edit_service = get_task_edit_service
set_edit_service = set_task_edit_service
reset_edit_service = reset_task_edit_service


_edit_service_module.configure_default_task_edit_service_factory(
    DatabaseTaskEditService
)


_LEGACY_SECURITY_EXPORTS = frozenset({
    "CSRF_SESSION_KEY",
    "inline_edit_csrf_token",
    "validate_inline_edit_csrf_token",
    "inline_edit_write_error_response",
    "inline_edit_write_error",
})


def __getattr__(name: str) -> Any:
    if name in _LEGACY_SECURITY_EXPORTS:
        from services import edit_request_security

        return getattr(edit_request_security, name)
    raise AttributeError(
        f"module {__name__!r} has no attribute {name!r}"
    )
