import re

import pytest

from services import task_edit_service
from services.task_edit_service import (
    FakeTaskEditService,
    InlineEditAlreadyResolvedError,
    InlineEditConflictError,
    InlineEditOutcomeUnknownError,
    InlineEditUpstreamError,
    InlineEditUpstreamTimeoutError,
    InlineEditValidationError,
)


@pytest.fixture
def client(temp_db, monkeypatch):
    import app as flask_app

    flask_app.app.config["TESTING"] = True
    monkeypatch.delenv("SCOUT_INLINE_EDITING_ENABLED", raising=False)
    monkeypatch.delenv("INLINE_EDITING_ENABLED", raising=False)
    monkeypatch.delenv("SCOUT_READ_ONLY", raising=False)
    monkeypatch.delenv("READ_ONLY_MODE", raising=False)
    monkeypatch.delenv("READ_ONLY", raising=False)
    monkeypatch.setitem(flask_app.app.config, "INLINE_EDITING_ENABLED", None)
    monkeypatch.setitem(flask_app.app.config, "READ_ONLY_MODE", None)
    monkeypatch.setitem(flask_app.app.config, "TASK_EDIT_SERVICE", None)
    task_edit_service.reset_task_edit_service()
    try:
        with flask_app.app.test_client() as test_client:
            yield test_client
    finally:
        task_edit_service.reset_task_edit_service()


def _csrf_token(client):
    response = client.get("/")
    assert response.status_code == 200
    match = re.search(
        r'<meta name="csrf-token" content="([^"]+)"',
        response.get_data(as_text=True),
    )
    assert match
    return match.group(1)


def _valid_payload(**overrides):
    payload = {
        "qid": "Q42",
        "taskType": "missing_birthdate",
        "expectedLabel": "Original Label",
        "changes": {
            "label": " Updated label ",
            "action": " Updated action ",
            "hint": " Updated hint ",
        },
    }
    payload.update(overrides)
    return payload


def _post_edit(client, token, payload):
    return client.post(
        "/api/tasks/edits",
        json=payload,
        headers={"X-CSRF-Token": token},
    )


def test_post_edit_route_invokes_injected_fake_service(client):
    fake = FakeTaskEditService(result={"status": "saved"})
    client.application.config["TASK_EDIT_SERVICE"] = fake
    token = _csrf_token(client)

    response = _post_edit(client, token, _valid_payload())

    assert response.status_code == 200
    assert response.get_json() == {
        "status": "saved",
        "qid": "Q42",
        "taskType": "missing_birthdate",
    }
    assert fake.calls == [{
        "edit": {
            "qid": "Q42",
            "taskType": "missing_birthdate",
            "changes": {
                "label": "Updated label",
                "action": "Updated action",
                "hint": "Updated hint",
            },
            "expectedLabel": "Original Label",
        },
        "expected_label": "Original Label",
    }]


def test_post_edit_route_uses_process_wide_service_interface(client):
    class ApplyEditService:
        def __init__(self):
            self.calls = []

        def apply_edit(self, edit):
            self.calls.append(edit)
            return {"status": "saved"}

    fake = ApplyEditService()
    task_edit_service.set_task_edit_service(fake)
    token = _csrf_token(client)

    response = _post_edit(client, token, _valid_payload())

    assert response.status_code == 200
    assert response.get_json() == {
        "status": "saved",
        "qid": "Q42",
        "taskType": "missing_birthdate",
    }
    assert len(fake.calls) == 1
    assert fake.calls[0]["qid"] == "Q42"


def test_post_edit_route_normalizes_service_result_objects(client):
    class EditResult:
        status = "saved"
        qid = "Q42"
        task_type = "missing_birthdate"

    class ResultService:
        def apply_edit(self, edit):
            return EditResult()

    client.application.config["TASK_EDIT_SERVICE"] = ResultService()
    token = _csrf_token(client)

    response = _post_edit(client, token, _valid_payload())

    assert response.status_code == 200
    assert response.get_json() == {
        "status": "saved",
        "qid": "Q42",
        "taskType": "missing_birthdate",
    }


def test_post_edit_route_rejects_unparseable_or_non_object_json(client):
    fake = FakeTaskEditService()
    client.application.config["TASK_EDIT_SERVICE"] = fake
    token = _csrf_token(client)

    malformed = client.post(
        "/api/tasks/edits",
        data="{",
        content_type="application/json",
        headers={"X-CSRF-Token": token},
    )
    array = client.post(
        "/api/tasks/edits",
        json=["not", "an", "object"],
        headers={"X-CSRF-Token": token},
    )

    for response in (malformed, array):
        assert response.status_code == 400
        assert response.get_json() == {
            "error": "Invalid edit request.",
            "code": "invalid_request",
            "outcome": "not_applied",
            "retryable": False,
        }
    assert fake.calls == []


def test_post_edit_route_validates_request_fields_and_types(client):
    fake = FakeTaskEditService()
    client.application.config["TASK_EDIT_SERVICE"] = fake
    token = _csrf_token(client)

    missing_qid = _post_edit(
        client,
        token,
        {
            "taskType": "missing_birthdate",
            "changes": {"label": "Label", "action": "Action"},
        },
    )
    assert missing_qid.status_code == 400
    body = missing_qid.get_json()
    assert body["code"] == "validation_error"
    assert body["fieldErrors"] == {"qid": "Invalid qid."}
    assert body["fieldErrorCodes"] == {"qid": "qid_invalid"}

    invalid_changes = _post_edit(
        client,
        token,
        {
            "qid": "Q42",
            "taskType": "missing_birthdate",
            "changes": ["not", "a", "mapping"],
        },
    )
    assert invalid_changes.status_code == 400
    body = invalid_changes.get_json()
    assert body["code"] == "validation_error"
    assert body["fieldErrors"] == {"changes": "Invalid edit changes."}
    assert body["fieldErrorCodes"] == {"changes": "changes_invalid"}

    unsupported_type = _post_edit(
        client,
        token,
        _valid_payload(taskType="missing_award"),
    )
    assert unsupported_type.status_code == 400
    body = unsupported_type.get_json()
    assert body["code"] == "validation_error"
    assert body["fieldErrors"] == {"taskType": "Invalid taskType."}
    assert body["fieldErrorCodes"] == {"taskType": "task_type_invalid"}

    wrong_field_types = _post_edit(
        client,
        token,
        _valid_payload(
            changes={
                "label": 42,
                "action": ["not", "text"],
                "hint": {"unexpected": True},
            }
        ),
    )
    assert wrong_field_types.status_code == 400
    body = wrong_field_types.get_json()
    assert body["code"] == "validation_error"
    assert body["fieldErrors"] == {
        "label": "Task label must be text.",
        "action": "What to do must be text.",
        "hint": "Where to look must be text.",
    }
    assert body["fieldErrorCodes"] == {
        "label": "label_invalid",
        "action": "action_invalid",
        "hint": "hint_invalid",
    }
    assert fake.calls == []


@pytest.mark.parametrize(
    "error,status,code,outcome,retryable",
    [
        (
            InlineEditValidationError(
                "Please fix the highlighted fields.",
                field_errors={"label": "Task label is required."},
                field_error_codes={"label": "label_required"},
            ),
            400,
            "validation_error",
            "not_applied",
            True,
        ),
        (
            InlineEditConflictError("This task changed."),
            409,
            "conflict",
            "not_applied",
            False,
        ),
        (
            InlineEditAlreadyResolvedError("This task was resolved."),
            409,
            "already_resolved",
            "not_applied",
            False,
        ),
        (
            InlineEditUpstreamError("Storage unavailable."),
            502,
            "upstream_failure",
            "not_applied",
            True,
        ),
        (
            InlineEditUpstreamTimeoutError("Save timed out."),
            504,
            "upstream_timeout",
            "unknown",
            False,
        ),
        (
            InlineEditOutcomeUnknownError("Outcome unknown."),
            502,
            "upstream_outcome_unknown",
            "unknown",
            False,
        ),
    ],
)
def test_post_edit_route_maps_service_errors(
    client,
    error,
    status,
    code,
    outcome,
    retryable,
):
    fake = FakeTaskEditService(error=error)
    client.application.config["TASK_EDIT_SERVICE"] = fake
    token = _csrf_token(client)

    response = _post_edit(client, token, _valid_payload())

    assert response.status_code == status
    body = response.get_json()
    assert body["error"] == error.message
    assert body["code"] == code
    assert body["outcome"] == outcome
    assert body["retryable"] is retryable
    if error.field_errors:
        assert body["fieldErrors"] == error.field_errors
    if error.field_error_codes:
        assert body["fieldErrorCodes"] == error.field_error_codes
    assert len(fake.calls) == 1


def test_post_edit_route_maps_unexpected_service_failure_to_unknown(client):
    fake = FakeTaskEditService(error=RuntimeError("database offline"))
    client.application.config["TASK_EDIT_SERVICE"] = fake
    token = _csrf_token(client)

    response = _post_edit(client, token, _valid_payload())

    assert response.status_code == 502
    assert response.get_json() == {
        "error": (
            "Could not confirm whether your changes were saved. "
            "Check the item on Wikidata before trying again."
        ),
        "code": "upstream_outcome_unknown",
        "outcome": "unknown",
        "retryable": False,
    }
    assert len(fake.calls) == 1
