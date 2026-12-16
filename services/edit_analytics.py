"""Privacy-safe analytics for the inline task editing funnel.

Events contain only an allowlisted event name and an implemented catalog task
type. Free-text form values, labels, QIDs, usernames, credentials, and other
personal data are rejected by the schema and never persisted.

Production recording stores aggregate counts in
``edit_funnel_analytics_daily`` by ``(event, task_type, UTC date)``. Tests can
inject :class:`FakeEditEventRecorder` via :func:`set_edit_event_recorder` or
pass a recorder explicitly to :func:`record_edit_event`.
"""

from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from database.db import ensure_schema, get_connection
from services.property_catalog import property_task_types

ANALYTICS_RETENTION_DAYS = 90

EDITOR_OPENED = "editor_opened"
EDITOR_CANCELLED = "editor_cancelled"
EDITOR_SUBMITTED = "editor_submitted"
EDITOR_SUCCEEDED = "editor_succeeded"
EDITOR_ALREADY_RESOLVED = "editor_already_resolved"
EDITOR_CONFLICTED = "editor_conflicted"
EDITOR_FAILED = "editor_failed"

EDIT_FUNNEL_EVENTS = (
    EDITOR_OPENED,
    EDITOR_CANCELLED,
    EDITOR_SUBMITTED,
    EDITOR_SUCCEEDED,
    EDITOR_ALREADY_RESOLVED,
    EDITOR_CONFLICTED,
    EDITOR_FAILED,
)
EDIT_EVENT_TYPES = EDIT_FUNNEL_EVENTS
EDIT_FUNNEL_EVENT_SET = frozenset(EDIT_FUNNEL_EVENTS)

# Only these fields are accepted in an event payload. The canonical API field
# is ``taskType``; ``task_type`` is accepted as an input alias and normalized.
ALLOWED_EVENT_FIELDS = frozenset({"event", "taskType", "task_type"})
CANONICAL_EVENT_FIELDS = frozenset({"event", "taskType"})

EDIT_OUTCOME_EVENTS = {
    "succeeded": EDITOR_SUCCEEDED,
    "success": EDITOR_SUCCEEDED,
    "already_resolved": EDITOR_ALREADY_RESOLVED,
    "conflict": EDITOR_CONFLICTED,
    "conflicted": EDITOR_CONFLICTED,
    "failed": EDITOR_FAILED,
    "failure": EDITOR_FAILED,
}


class EditAnalyticsError(ValueError):
    """Raised when an edit-funnel event violates the analytics schema."""


class FakeEditEventRecorder:
    """In-memory event recorder for automated tests."""

    def __init__(self):
        self.events: list[dict[str, str]] = []

    def record(self, event: Mapping[str, str]) -> None:
        self.events.append(dict(event))

    def clear(self) -> None:
        self.events.clear()


class DatabaseEditEventRecorder:
    """Aggregate validated edit events in SQLite by event, task type, and day."""

    def record(self, event: Mapping[str, str]) -> None:
        validated = validate_edit_event(event)
        today = datetime.now(timezone.utc).date()
        metric_date = today.isoformat()
        retention_start = (
            today - timedelta(days=ANALYTICS_RETENTION_DAYS - 1)
        ).isoformat()

        ensure_schema()
        conn = get_connection()
        try:
            with conn:
                conn.execute(
                    """
                    DELETE FROM edit_funnel_analytics_daily
                    WHERE metric_date < ?
                    """,
                    (retention_start,),
                )
                conn.execute(
                    """
                    INSERT INTO edit_funnel_analytics_daily (
                        event, task_type, metric_date, event_count
                    ) VALUES (?, ?, ?, 1)
                    ON CONFLICT(event, task_type, metric_date)
                    DO UPDATE SET event_count = event_count + 1
                    """,
                    (
                        validated["event"],
                        validated["taskType"],
                        metric_date,
                    ),
                )
        finally:
            conn.close()


def _allowed_task_types() -> frozenset[str]:
    return frozenset(property_task_types())


def validate_edit_event(event: Any) -> dict[str, str]:
    """Validate an edit-funnel event and return its canonical safe payload.

    Raises :class:`EditAnalyticsError` for unknown event names, unsupported
    task types, malformed values, or any unexpected field. Rejection is
    deliberate: arbitrary form content or personal data can never pass through
    the schema into a recorder or database.
    """
    if not isinstance(event, Mapping):
        raise EditAnalyticsError("Edit analytics event must be a JSON object.")

    unexpected = sorted(set(event) - ALLOWED_EVENT_FIELDS)
    if unexpected:
        raise EditAnalyticsError(
            "Unexpected edit analytics field(s): "
            + ", ".join(unexpected)
            + "."
        )
    if "taskType" in event and "task_type" in event:
        raise EditAnalyticsError(
            "Edit analytics event must use only one task type field."
        )

    name = event.get("event")
    if not isinstance(name, str) or name not in EDIT_FUNNEL_EVENT_SET:
        raise EditAnalyticsError(
            "Unknown edit analytics event. Expected one of: "
            + ", ".join(EDIT_FUNNEL_EVENTS)
            + "."
        )

    task_type = (
        event.get("taskType")
        if "taskType" in event
        else event.get("task_type")
    )
    if not isinstance(task_type, str) or not task_type.strip():
        raise EditAnalyticsError(
            "Edit analytics event requires a taskType."
        )
    task_type = task_type.strip()
    if task_type not in _allowed_task_types():
        raise EditAnalyticsError(
            "Unsupported taskType for edit analytics event."
        )

    return {"event": name, "taskType": task_type}


def get_edit_event_recorder() -> Any:
    return _event_recorder


def set_edit_event_recorder(recorder: Optional[Any]) -> Any:
    """Replace the process-wide recorder and return the previous one.

    Passing ``None`` restores the default database recorder.
    """
    global _event_recorder
    previous = _event_recorder
    if recorder is None:
        _event_recorder = DatabaseEditEventRecorder()
    elif not callable(getattr(recorder, "record", None)):
        raise TypeError(
            "Edit event recorder must provide a record(event) method."
        )
    else:
        _event_recorder = recorder
    return previous


def reset_edit_event_recorder() -> None:
    set_edit_event_recorder(None)


_event_recorder: Any = DatabaseEditEventRecorder()


def record_edit_event(
    event: Any,
    task_type: Optional[str] = None,
    *,
    recorder: Optional[Any] = None,
) -> dict[str, str]:
    """Validate and record one edit-funnel event.

    ``event`` may be a mapping with ``event`` and ``taskType`` fields, or an
    event name paired with ``task_type``. The validated canonical payload is
    returned.
    """
    if task_type is not None:
        payload: Any = {"event": event, "taskType": task_type}
    else:
        payload = event
    validated = validate_edit_event(payload)
    active_recorder = recorder if recorder is not None else _event_recorder
    active_recorder.record(validated)
    return validated


record_event = record_edit_event


def record_edit_outcome(
    task_type: str,
    outcome: str,
    *,
    recorder: Optional[Any] = None,
) -> dict[str, str]:
    """Record a backend edit-submission outcome as a canonical funnel event."""
    if not isinstance(outcome, str) or outcome not in EDIT_OUTCOME_EVENTS:
        raise EditAnalyticsError(
            "Unknown edit outcome. Expected one of: "
            + ", ".join(sorted(EDIT_OUTCOME_EVENTS))
            + "."
        )
    return record_edit_event(
        EDIT_OUTCOME_EVENTS[outcome],
        task_type,
        recorder=recorder,
    )
