import pytest
from flask import Flask

from services.edit_errors import (
    EDIT_ERROR_DEFINITIONS,
    EditErrorCode,
    EditServiceError,
    register_edit_error_handlers,
)


@pytest.mark.parametrize(
    ("code", "status"),
    [
        (EditErrorCode.VALIDATION_ERROR, 400),
        (EditErrorCode.EDIT_CONFLICT, 409),
        (EditErrorCode.TASK_ALREADY_RESOLVED, 409),
        (EditErrorCode.UPSTREAM_UNAVAILABLE, 503),
        (EditErrorCode.UPSTREAM_RATE_LIMITED, 429),
        (EditErrorCode.INTERNAL_ERROR, 500),
    ],
)
def test_edit_error_has_stable_code_and_status(code, status):
    error = EditServiceError(code)

    assert error.code is code
    assert error.status_code == status
    assert EDIT_ERROR_DEFINITIONS[code].status_code == status


@pytest.mark.parametrize("code", list(EditErrorCode))
def test_edit_error_payload_has_consistent_safe_structure(code):
    error = EditServiceError(code)
    payload = error.to_payload()

    assert set(payload) == {"code", "message_key", "message"}
    assert payload["code"] == code.value
    assert payload["message_key"].startswith("errors-edit-")
    assert payload["message"]
    assert "Traceback" not in payload["message"]


@pytest.mark.parametrize("code", list(EditErrorCode))
def test_flask_handler_returns_standard_json_response(code):
    app = Flask(__name__)
    register_edit_error_handlers(app)

    @app.get("/edit")
    def edit():
        raise EditServiceError(code)

    response = app.test_client().get("/edit")
    payload = response.get_json()

    assert response.status_code == EDIT_ERROR_DEFINITIONS[code].status_code
    assert set(payload) == {"error"}
    assert payload["error"] == EditServiceError(code).to_payload()


def test_internal_error_does_not_expose_exception_details():
    error = EditServiceError(EditErrorCode.INTERNAL_ERROR)
    payload = error.to_payload()

    assert "database password" not in str(payload)
    assert "sensitive stack trace" not in str(payload)


def test_unknown_edit_error_code_is_rejected():
    with pytest.raises(ValueError, match="Unknown edit error code"):
        EditServiceError("NOT_A_REAL_ERROR")
