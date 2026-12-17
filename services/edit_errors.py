"""Reusable structured errors for future Wikidata edit endpoints."""

from dataclasses import dataclass
from enum import Enum

from flask import jsonify


class EditErrorCode(str, Enum):
    VALIDATION_ERROR = "VALIDATION_ERROR"
    EDIT_CONFLICT = "EDIT_CONFLICT"
    TASK_ALREADY_RESOLVED = "TASK_ALREADY_RESOLVED"
    UPSTREAM_UNAVAILABLE = "UPSTREAM_UNAVAILABLE"
    UPSTREAM_RATE_LIMITED = "UPSTREAM_RATE_LIMITED"
    INTERNAL_ERROR = "INTERNAL_ERROR"


@dataclass(frozen=True)
class EditErrorDefinition:
    status_code: int
    message_key: str
    message: str


EDIT_ERROR_DEFINITIONS = {
    EditErrorCode.VALIDATION_ERROR: EditErrorDefinition(
        400,
        "errors-edit-validation",
        "The edit contains invalid information.",
    ),
    EditErrorCode.EDIT_CONFLICT: EditErrorDefinition(
        409,
        "errors-edit-conflict",
        "The item has changed. Refresh it and try again.",
    ),
    EditErrorCode.TASK_ALREADY_RESOLVED: EditErrorDefinition(
        409,
        "errors-edit-already-resolved",
        "This task has already been resolved.",
    ),
    EditErrorCode.UPSTREAM_UNAVAILABLE: EditErrorDefinition(
        503,
        "errors-edit-upstream-unavailable",
        "Wikidata is temporarily unavailable. Please try again later.",
    ),
    EditErrorCode.UPSTREAM_RATE_LIMITED: EditErrorDefinition(
        429,
        "errors-edit-rate-limited",
        "Wikidata is receiving too many requests. Please wait and try again.",
    ),
    EditErrorCode.INTERNAL_ERROR: EditErrorDefinition(
        500,
        "errors-edit-internal",
        "An unexpected error occurred. Please try again later.",
    ),
}


class EditServiceError(Exception):
    """An edit failure with a stable code and safe client-facing response."""

    def __init__(self, code):
        try:
            self.code = EditErrorCode(code)
        except ValueError as exc:
            raise ValueError(f"Unknown edit error code: {code}") from exc

        self.definition = EDIT_ERROR_DEFINITIONS[self.code]
        super().__init__(self.definition.message)

    @property
    def status_code(self):
        return self.definition.status_code

    def to_payload(self):
        """Return the stable, safe error object used by the frontend."""
        return {
            "code": self.code.value,
            "message_key": self.definition.message_key,
            "message": self.definition.message,
        }


def handle_edit_service_error(error):
    """Convert an edit service error into the standard JSON response."""
    return jsonify({"error": error.to_payload()}), error.status_code


def register_edit_error_handlers(app):
    """Register the edit-specific handler without changing other API errors."""
    app.register_error_handler(EditServiceError, handle_edit_service_error)

