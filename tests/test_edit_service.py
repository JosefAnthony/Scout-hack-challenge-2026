import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from services import edit_service
from services.edit_service import (
    OUTCOME_NOT_APPLIED,
    OUTCOME_UNKNOWN,
    REQUEST_MODEL_BY_TASK_TYPE,
    SUPPORTED_TASK_TYPES,
    DatabaseTaskEditService,
    DescriptionEditChanges,
    EditErrorResponse,
    EditResponse,
    EditResult,
    FakeEditService,
    FakeTaskEditService,
    GenreEditChanges,
    InlineEditAlreadyResolvedError,
    InlineEditConflictError,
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
    ReferenceEditChanges,
    TaskEditService,
    apply_edit_to_task_store,
    build_edit_payload,
    execute_inline_edit,
    get_task_edit_service,
    invoke_edit_service,
    normalize_edit_result,
    parse_inline_edit_request,
    reset_task_edit_service,
    set_task_edit_service,
    validate_inline_edit_request,
)
from services.property_catalog import property_task_types

TASK_MODELS = {
    "missing_birthdate": MissingBirthdateEditRequest,
    "missing_genre": MissingGenreEditRequest,
    "missing_description": MissingDescriptionEditRequest,
    "missing_reference": MissingReferenceEditRequest,
    "missing_official_website": MissingOfficialWebsiteEditRequest,
    "missing_place_of_birth": MissingPlaceOfBirthEditRequest,
}


def _raw_changes(task_type):
    changes = {
        "label": " Updated label ",
        "action": " Updated action ",
        "hint": " Updated hint ",
    }
    if task_type == "missing_genre":
        changes["genre"] = " Afrobeats "
    elif task_type == "missing_description":
        changes["language"] = " fr "
    elif task_type == "missing_reference":
        changes["statement"] = " Q401$statement-1 "
    return changes


def _raw_payload(task_type="missing_birthdate", **overrides):
    payload = {
        "qid": " Q42 ",
        "taskType": task_type,
        "changes": _raw_changes(task_type),
        "expectedLabel": "Original Label",
    }
    payload.update(overrides)
    return payload


def _expected_changes(task_type):
    changes = {
        "label": "Updated label",
        "action": "Updated action",
        "hint": "Updated hint",
    }
    if task_type == "missing_genre":
        changes["genre"] = "Afrobeats"
    elif task_type == "missing_description":
        changes["language"] = "fr"
    elif task_type == "missing_reference":
        changes["statement"] = "Q401$statement-1"
    return changes


def _expected_payload(task_type="missing_birthdate"):
    return {
        "qid": "Q42",
        "taskType": task_type,
        "changes": _expected_changes(task_type),
        "expectedLabel": "Original Label",
    }


def test_edit_service_module_imports_without_flask():
    source = Path(edit_service.__file__).read_text(encoding="utf-8")
    assert "import flask" not in source.lower()
    assert "from flask" not in source.lower()

    project_root = Path(__file__).resolve().parents[1]
    script = (
        "import sys\n"
        "import services.edit_service\n"
        "import services.task_edit_service\n"
        "bad = [m for m in sys.modules "
        "if m == 'flask' or m.startswith('flask.')]\n"
        "assert not bad, bad\n"
    )
    completed = subprocess.run(
        [sys.executable, "-c", script],
        cwd=project_root,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr


def test_task_edit_service_facade_reexports_the_pure_service_api():
    from services import task_edit_service

    assert task_edit_service.parse_inline_edit_request is (
        parse_inline_edit_request
    )
    assert task_edit_service.validate_inline_edit_request is (
        validate_inline_edit_request
    )
    assert task_edit_service.build_edit_payload is build_edit_payload
    assert task_edit_service.execute_inline_edit is execute_inline_edit
    assert task_edit_service.FakeTaskEditService is FakeTaskEditService
    assert task_edit_service.TaskEditService is TaskEditService


def test_supported_task_types_cover_all_six_catalog_types():
    assert len(SUPPORTED_TASK_TYPES) == 6
    assert set(SUPPORTED_TASK_TYPES) == set(property_task_types())
    assert set(SUPPORTED_TASK_TYPES) == set(TASK_MODELS)
    assert set(REQUEST_MODEL_BY_TASK_TYPE) == set(SUPPORTED_TASK_TYPES)
    assert REQUEST_MODEL_BY_TASK_TYPE == TASK_MODELS


@pytest.mark.parametrize("task_type", SUPPORTED_TASK_TYPES)
def test_parse_request_returns_task_specific_model_and_canonical_payload(
    task_type,
):
    request = parse_inline_edit_request(_raw_payload(task_type))

    assert type(request) is TASK_MODELS[task_type]
    assert isinstance(request, InlineEditRequest)
    assert request.qid == "Q42"
    assert request.task_type == task_type
    assert request.taskType == task_type
    assert request.expected_label == "Original Label"
    assert request.changes.label == "Updated label"

    expected = _expected_payload(task_type)
    assert request.to_edit_payload() == expected
    assert build_edit_payload(request) == expected
    assert validate_inline_edit_request(_raw_payload(task_type)) == expected
    assert build_edit_payload(_raw_payload(task_type)) == expected


def test_task_specific_change_models_expose_their_extra_fields():
    genre = parse_inline_edit_request(_raw_payload("missing_genre"))
    description = parse_inline_edit_request(_raw_payload("missing_description"))
    reference = parse_inline_edit_request(_raw_payload("missing_reference"))

    assert isinstance(genre.changes, GenreEditChanges)
    assert genre.changes.genre == "Afrobeats"
    assert isinstance(description.changes, DescriptionEditChanges)
    assert description.changes.language == "fr"
    assert isinstance(reference.changes, ReferenceEditChanges)
    assert reference.changes.statement == "Q401$statement-1"


def test_missing_description_omitted_language_serializes_as_null():
    payload = _raw_payload("missing_description")
    del payload["changes"]["language"]

    request = parse_inline_edit_request(payload)

    assert request.changes.language is None
    assert build_edit_payload(request)["changes"]["language"] is None


def test_unknown_change_fields_are_preserved_in_built_payload():
    payload = _raw_payload("missing_birthdate")
    payload["changes"]["customNote"] = "keep me"
    payload["changes"]["label"] = " New label "

    built = validate_inline_edit_request(payload)

    assert built["changes"]["customNote"] == "keep me"
    assert built["changes"]["label"] == "New label"


@pytest.mark.parametrize("task_type", SUPPORTED_TASK_TYPES)
def test_validation_reports_required_common_and_task_specific_fields(task_type):
    with pytest.raises(InlineEditValidationError) as exc_info:
        parse_inline_edit_request({
            "qid": "Q42",
            "taskType": task_type,
            "changes": {},
        })

    error = exc_info.value
    assert error.message == "Please fix the highlighted fields."
    assert error.outcome == OUTCOME_NOT_APPLIED
    assert error.retryable is True
    assert error.field_errors["label"] == "Task label is required."
    assert error.field_errors["action"] == "What to do is required."
    assert error.field_error_codes["label"] == "label_required"
    assert error.field_error_codes["action"] == "action_required"
    if task_type == "missing_genre":
        assert error.field_errors["genre"] == "Enter one genre value."
        assert error.field_error_codes["genre"] == "genre_required"
    if task_type == "missing_reference":
        assert error.field_errors["statement"] == (
            "Select a statement to reference."
        )
        assert error.field_error_codes["statement"] == "statement_required"


def test_validation_rejects_invalid_shape_and_task_specific_values():
    shape_cases = [
        (["not", "an", "object"], "request", "request_invalid"),
        (_raw_payload(qid="not-a-qid"), "qid", "qid_invalid"),
        (_raw_payload(taskType="bad task type"), "taskType", "task_type_invalid"),
        (_raw_payload(taskType="missing_award"), "taskType", "task_type_invalid"),
        (_raw_payload(changes=["bad"]), "changes", "changes_invalid"),
        (
            _raw_payload(expectedLabel=["bad"]),
            "expectedLabel",
            "expected_label_invalid",
        ),
    ]
    for payload, field, code in shape_cases:
        with pytest.raises(InlineEditValidationError) as exc_info:
            parse_inline_edit_request(payload)
        assert field in exc_info.value.field_errors
        assert exc_info.value.field_error_codes == {field: code}

    genre_payload = _raw_payload("missing_genre")
    genre_payload["changes"]["genres"] = ["Afrobeats", "Highlife"]
    with pytest.raises(InlineEditValidationError) as exc_info:
        parse_inline_edit_request(genre_payload)
    assert exc_info.value.field_error_codes == {"genre": "genre_required"}

    language_payload = _raw_payload("missing_description")
    language_payload["changes"]["language"] = "not a language"
    with pytest.raises(InlineEditValidationError) as exc_info:
        parse_inline_edit_request(language_payload)
    assert exc_info.value.field_error_codes == {"language": "language_invalid"}

    reference_payload = _raw_payload("missing_reference")
    reference_payload["changes"]["statement"] = "   "
    with pytest.raises(InlineEditValidationError) as exc_info:
        parse_inline_edit_request(reference_payload)
    assert exc_info.value.field_error_codes == {
        "statement": "statement_required"
    }


def test_result_and_response_models_serialize_structured_payloads():
    result = EditResult(
        status="saved",
        qid="Q42",
        task_type="missing_genre",
    )
    assert result.taskType == "missing_genre"
    assert result.to_dict() == {
        "status": "saved",
        "qid": "Q42",
        "taskType": "missing_genre",
    }
    assert EditResponse.success(result).to_dict() == result.to_dict()
    assert EditResponse.success(result).status_code == 200

    error_response = EditErrorResponse(
        status_code=400,
        error="Please fix the highlighted fields.",
        code="validation_error",
        outcome=OUTCOME_NOT_APPLIED,
        retryable=True,
        field_errors={"label": "Task label is required."},
        field_error_codes={"label": "label_required"},
    )
    assert error_response.to_dict() == {
        "error": "Please fix the highlighted fields.",
        "code": "validation_error",
        "outcome": "not_applied",
        "retryable": True,
        "fieldErrors": {"label": "Task label is required."},
        "fieldErrorCodes": {"label": "label_required"},
    }
    assert EditErrorResponse(
        status_code=409,
        error="Conflict",
        code="conflict",
    ).to_dict() == {
        "error": "Conflict",
        "code": "conflict",
        "outcome": "not_applied",
        "retryable": False,
    }


@pytest.mark.parametrize(
    "error,status,code,outcome,retryable",
    [
        (InlineEditValidationError("Fix fields."), 400, "validation_error",
         "not_applied", True),
        (InlineEditConflictError("Changed."), 409, "conflict",
         "not_applied", False),
        (InlineEditAlreadyResolvedError("Resolved."), 409, "already_resolved",
         "not_applied", False),
        (InlineEditUpstreamError("Unavailable."), 502, "upstream_failure",
         "not_applied", True),
        (InlineEditUpstreamTimeoutError("Timed out."), 504, "upstream_timeout",
         "unknown", False),
        (InlineEditOutcomeUnknownError("Unknown."), 502,
         "upstream_outcome_unknown", "unknown", False),
    ],
)
def test_edit_error_classes_map_to_structured_responses(
    error,
    status,
    code,
    outcome,
    retryable,
):
    response = error.to_response()
    assert response.status_code == status
    assert response.code == code
    assert response.outcome == outcome
    assert response.retryable is retryable
    assert error.to_dict() == {
        "error": error.message,
        "code": code,
        "outcome": outcome,
        "retryable": retryable,
    }
    envelope = EditResponse.failure(error)
    assert envelope.status_code == status
    assert envelope.to_dict() == error.to_dict()


def test_normalize_edit_result_handles_mappings_objects_and_defaults():
    assert normalize_edit_result(
        {"status": "saved", "qid": "Q7", "taskType": "missing_genre"},
        qid="Q42",
        task_type="missing_birthdate",
    ) == EditResult(status="saved", qid="Q7", task_type="missing_genre")

    assert normalize_edit_result(
        {"status": "  "},
        qid="Q42",
        task_type="missing_reference",
    ) == EditResult(status="saved", qid="Q42", task_type="missing_reference")

    class ServiceResult:
        status = " saved "
        qid = " Q99 "
        task_type = " missing_description "

    assert normalize_edit_result(
        ServiceResult(),
        qid="Q1",
        task_type="missing_birthdate",
    ) == EditResult(
        status="saved",
        qid="Q99",
        task_type="missing_description",
    )

    assert normalize_edit_result(
        None,
        qid="Q42",
        task_type="missing_official_website",
    ) == EditResult(
        status="saved",
        qid="Q42",
        task_type="missing_official_website",
    )


@pytest.mark.parametrize("task_type", SUPPORTED_TASK_TYPES)
def test_execute_inline_edit_routes_all_task_types_through_fake_service(
    task_type,
):
    fake = FakeTaskEditService()
    result = execute_inline_edit(_raw_payload(task_type), fake)

    assert result == EditResult(status="saved", qid="Q42", task_type=task_type)
    assert fake.calls == [{
        "edit": _expected_payload(task_type),
        "expected_label": "Original Label",
    }]


def test_fake_edit_service_supports_custom_results_errors_and_clearing():
    custom_result = {
        "status": "saved",
        "qid": "Q42",
        "taskType": "missing_genre",
    }
    fake = FakeTaskEditService(result=custom_result)
    custom_result["qid"] = "Q99"
    result = execute_inline_edit(_raw_payload("missing_genre"), fake)
    assert result.qid == "Q42"
    assert result.status == "saved"
    assert FakeEditService is FakeTaskEditService

    fake.clear()
    assert fake.calls == []

    failing = FakeTaskEditService(error=InlineEditConflictError("Changed."))
    with pytest.raises(InlineEditConflictError):
        execute_inline_edit(_raw_payload(), failing)
    assert len(failing.calls) == 1


def test_execute_inline_edit_validation_error_does_not_call_service():
    fake = FakeTaskEditService()
    with pytest.raises(InlineEditValidationError):
        execute_inline_edit(
            {"qid": "Q42", "taskType": "missing_reference", "changes": {}},
            fake,
        )
    assert fake.calls == []


def test_invoke_edit_service_supports_method_aliases_and_callables():
    seen = []

    class ApplyOnly:
        def apply_edit(self, edit):
            seen.append(("apply_edit", edit))
            return {"status": "saved"}

    class TwoPositional:
        def apply(self, edit, label):
            seen.append(("apply", edit, label))
            return {"status": "saved"}

    def callable_service(edit, expected_label=None):
        seen.append(("callable", edit, expected_label))
        return {"status": "saved"}

    edit = validate_inline_edit_request(_raw_payload())
    assert invoke_edit_service(ApplyOnly(), edit) == {"status": "saved"}
    assert invoke_edit_service(TwoPositional(), edit) == {"status": "saved"}
    assert invoke_edit_service(callable_service, edit) == {"status": "saved"}
    assert seen[0][0] == "apply_edit"
    assert seen[0][1] == edit
    assert seen[1] == ("apply", edit, "Original Label")
    assert seen[2] == ("callable", edit, "Original Label")


def test_service_registry_injects_fake_and_restores_default():
    previous = get_task_edit_service()
    fake = FakeTaskEditService()
    try:
        assert set_task_edit_service(fake) is previous
        assert get_task_edit_service() is fake
        assert isinstance(fake, TaskEditService)

        with pytest.raises(TypeError):
            set_task_edit_service(object())

        reset_task_edit_service()
        default_service = get_task_edit_service()
        assert default_service is not fake
        assert callable(getattr(default_service, "apply_inline_edit", None))
    finally:
        set_task_edit_service(previous)


class _RecordingConnection:
    def __init__(self, error=None):
        self.error = error
        self.statements = []
        self.closed = False

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return False

    def execute(self, statement, params=()):
        if self.error is not None:
            raise self.error
        self.statements.append((statement, params))

    def close(self):
        self.closed = True


def _row(
    *,
    resolved_at=None,
    label="Original Label",
    language=None,
):
    return {
        "id": 7,
        "label": label,
        "action": "Original action",
        "language": language,
        "resolved_at": resolved_at,
    }


def test_database_service_reports_conflict_resolved_and_missing_rows():
    service = DatabaseTaskEditService(
        load_task_row=lambda qid, task_type: None,
        get_connection_fn=lambda: pytest.fail("should not connect"),
    )
    edit = validate_inline_edit_request(_raw_payload("missing_birthdate"))
    assert apply_edit_to_task_store(
        edit,
        expected_label="Original Label",
        load_task_row=lambda qid, task_type: None,
        get_connection_fn=lambda: pytest.fail("should not connect"),
    ) == EditResult(
        status="saved",
        qid="Q42",
        task_type="missing_birthdate",
    )
    assert service.apply_inline_edit(edit) == {
        "status": "saved",
        "qid": "Q42",
        "taskType": "missing_birthdate",
    }

    conflict_service = DatabaseTaskEditService(
        load_task_row=lambda qid, task_type: _row(),
        get_connection_fn=lambda: pytest.fail("should not connect"),
    )
    with pytest.raises(InlineEditConflictError):
        conflict_service.apply_inline_edit(
            edit,
            expected_label="Stale Label",
        )

    resolved_service = DatabaseTaskEditService(
        load_task_row=lambda qid, task_type: _row(
            resolved_at="2026-01-01T00:00:00Z"
        ),
        get_connection_fn=lambda: pytest.fail("should not connect"),
    )
    with pytest.raises(InlineEditAlreadyResolvedError):
        resolved_service.apply_inline_edit(edit)

    def failing_loader(qid, task_type):
        raise RuntimeError("cache unavailable")

    load_failure_service = DatabaseTaskEditService(load_task_row=failing_loader)
    with pytest.raises(InlineEditUpstreamError) as exc_info:
        load_failure_service.apply_inline_edit(edit)
    assert exc_info.value.outcome == OUTCOME_NOT_APPLIED
    assert exc_info.value.retryable is True


def test_database_service_updates_description_language_and_closes_connection():
    connection = _RecordingConnection()
    service = DatabaseTaskEditService(
        load_task_row=lambda qid, task_type: _row(language=None),
        get_connection_fn=lambda: connection,
    )
    edit = validate_inline_edit_request(_raw_payload("missing_description"))

    result = service.apply_inline_edit(edit, expected_label="Original Label")

    assert result == {
        "status": "saved",
        "qid": "Q42",
        "taskType": "missing_description",
    }
    assert connection.closed is True
    assert len(connection.statements) == 2
    assert "SET label = ?, action = ?" in connection.statements[0][0]
    assert connection.statements[0][1] == ("Updated label", "Updated action", 7)
    assert "SET language = ?" in connection.statements[1][0]
    assert connection.statements[1][1] == ("fr", 7)


def test_database_service_does_not_update_language_for_other_task_types():
    connection = _RecordingConnection()
    service = DatabaseTaskEditService(
        load_task_row=lambda qid, task_type: _row(),
        get_connection_fn=lambda: connection,
    )
    edit = validate_inline_edit_request(_raw_payload("missing_birthdate"))

    service.apply_inline_edit(edit)

    assert len(connection.statements) == 1
    assert connection.closed is True


def test_database_service_maps_write_timeout_and_errors():
    edit = validate_inline_edit_request(_raw_payload())

    timeout_connection = _RecordingConnection(
        error=TimeoutError("write timed out")
    )
    timeout_service = DatabaseTaskEditService(
        load_task_row=lambda qid, task_type: _row(),
        get_connection_fn=lambda: timeout_connection,
    )
    with pytest.raises(InlineEditUpstreamTimeoutError) as exc_info:
        timeout_service.apply_inline_edit(edit)
    assert exc_info.value.outcome == OUTCOME_UNKNOWN
    assert exc_info.value.retryable is False
    assert timeout_connection.closed is True

    locked_connection = _RecordingConnection(
        error=sqlite3.OperationalError("database is locked (timeout)")
    )
    locked_service = DatabaseTaskEditService(
        load_task_row=lambda qid, task_type: _row(),
        get_connection_fn=lambda: locked_connection,
    )
    with pytest.raises(InlineEditUpstreamTimeoutError):
        locked_service.apply_inline_edit(edit)

    error_connection = _RecordingConnection(
        error=sqlite3.OperationalError("disk I/O error during commit")
    )
    error_service = DatabaseTaskEditService(
        load_task_row=lambda qid, task_type: _row(),
        get_connection_fn=lambda: error_connection,
    )
    with pytest.raises(InlineEditOutcomeUnknownError) as exc_info:
        error_service.apply_inline_edit(edit)
    assert exc_info.value.outcome == OUTCOME_UNKNOWN
    assert exc_info.value.retryable is False
    assert error_connection.closed is True


def test_edit_payload_and_result_models_are_json_serializable():
    payload = build_edit_payload(parse_inline_edit_request(
        _raw_payload("missing_reference")
    ))
    result = EditResult(
        status="saved",
        qid="Q42",
        task_type="missing_reference",
    )
    assert json.loads(json.dumps(payload)) == payload
    assert json.loads(json.dumps(result.to_dict())) == result.to_dict()
