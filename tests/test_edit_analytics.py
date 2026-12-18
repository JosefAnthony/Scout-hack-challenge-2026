import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from services.edit_analytics import (
    EDIT_FUNNEL_EVENTS,
    EditAnalyticsError,
    FakeEditEventRecorder,
    get_edit_event_recorder,
    record_edit_event,
    record_edit_outcome,
    record_event,
    reset_edit_event_recorder,
    set_edit_event_recorder,
    validate_edit_event,
)
from services.property_catalog import property_task_types


@pytest.fixture(autouse=True)
def restore_edit_event_recorder():
    previous = get_edit_event_recorder()
    yield
    set_edit_event_recorder(previous)


@pytest.fixture
def client(temp_db):
    import app as flask_app

    flask_app.app.config["TESTING"] = True
    with flask_app.app.test_client() as test_client:
        yield test_client


def test_all_funnel_events_record_canonical_task_type_payloads():
    recorder = FakeEditEventRecorder()
    task_types = property_task_types()
    expected = []
    for index, event_name in enumerate(EDIT_FUNNEL_EVENTS):
        task_type = task_types[index % len(task_types)]
        payload = record_edit_event(
            event_name,
            task_type,
            recorder=recorder,
        )
        assert payload == {"event": event_name, "taskType": task_type}
        expected.append(payload)

    assert recorder.events == expected
    assert len(recorder.events) == 7
    assert all(
        set(event) == {"event", "taskType"}
        for event in recorder.events
    )


def test_event_mapping_input_and_task_type_alias_are_normalized():
    recorder = FakeEditEventRecorder()

    assert record_event(
        {"event": "editor_opened", "taskType": "missing_birthdate"},
        recorder=recorder,
    ) == {"event": "editor_opened", "taskType": "missing_birthdate"}
    assert record_edit_event(
        {"event": "editor_cancelled", "task_type": "missing_genre"},
        recorder=recorder,
    ) == {"event": "editor_cancelled", "taskType": "missing_genre"}
    assert recorder.events == [
        {"event": "editor_opened", "taskType": "missing_birthdate"},
        {"event": "editor_cancelled", "taskType": "missing_genre"},
    ]


def test_backend_outcome_mapping_records_all_result_events():
    recorder = FakeEditEventRecorder()
    outcomes = {
        "succeeded": "editor_succeeded",
        "already_resolved": "editor_already_resolved",
        "conflict": "editor_conflicted",
        "failed": "editor_failed",
    }

    for outcome, expected_event in outcomes.items():
        assert record_edit_outcome(
            "missing_description",
            outcome,
            recorder=recorder,
        ) == {
            "event": expected_event,
            "taskType": "missing_description",
        }

    assert [event["event"] for event in recorder.events] == list(
        outcomes.values()
    )
    assert all(
        event["taskType"] == "missing_description"
        for event in recorder.events
    )


@pytest.mark.parametrize(
    "payload",
    [
        None,
        [],
        "editor_opened",
        {"event": "editor_opened"},
        {"event": "unknown_event", "taskType": "missing_birthdate"},
        {"event": "", "taskType": "missing_birthdate"},
        {"event": "editor_opened", "taskType": ""},
        {"event": "editor_opened", "taskType": "free text value"},
        {"event": "editor_opened", "taskType": "missing_unknown"},
        {"event": "editor_opened", "taskType": ["missing_birthdate"]},
        {
            "event": "editor_opened",
            "taskType": "missing_birthdate",
            "task_type": "missing_birthdate",
        },
        {
            "event": "editor_opened",
            "taskType": "missing_birthdate",
            "label": "Private task label",
        },
        {
            "event": "editor_submitted",
            "taskType": "missing_genre",
            "action": "Free-text guidance",
        },
        {
            "event": "editor_submitted",
            "taskType": "missing_genre",
            "hint": "Free-text hint",
        },
        {
            "event": "editor_submitted",
            "taskType": "missing_genre",
            "genre": "Afrobeats",
        },
        {
            "event": "editor_submitted",
            "taskType": "missing_description",
            "language": "fr",
        },
        {
            "event": "editor_submitted",
            "taskType": "missing_reference",
            "statementId": "Q401$statement-1",
        },
        {
            "event": "editor_opened",
            "taskType": "missing_birthdate",
            "qid": "Q42",
        },
        {
            "event": "editor_cancelled",
            "taskType": "missing_birthdate",
            "username": "Example Editor",
        },
    ],
)
def test_schema_rejects_invalid_events_and_private_fields(payload):
    recorder = FakeEditEventRecorder()

    with pytest.raises(EditAnalyticsError):
        record_edit_event(payload, recorder=recorder)

    assert recorder.events == []


def test_validate_edit_event_rejects_unknown_fields_by_name():
    with pytest.raises(EditAnalyticsError, match="Unexpected edit analytics field"):
        validate_edit_event({
            "event": "editor_opened",
            "taskType": "missing_birthdate",
            "label": "Secret label",
            "username": "EditorOne",
        })


def test_database_recorder_aggregates_by_event_task_type_and_day(temp_db):
    reset_edit_event_recorder()

    record_edit_event("editor_opened", "missing_birthdate")
    record_edit_event("editor_opened", "missing_birthdate")
    record_edit_event("editor_opened", "missing_genre")
    record_edit_event("editor_succeeded", "missing_birthdate")

    conn = sqlite3.connect(temp_db)
    columns = {
        row[1]
        for row in conn.execute(
            "PRAGMA table_info(edit_funnel_analytics_daily)"
        ).fetchall()
    }
    rows = conn.execute(
        """
        SELECT event, task_type, metric_date, event_count
        FROM edit_funnel_analytics_daily
        ORDER BY event, task_type
        """
    ).fetchall()
    conn.close()

    today = datetime.now(timezone.utc).date().isoformat()
    assert columns == {
        "event",
        "task_type",
        "metric_date",
        "event_count",
    }
    assert rows == [
        ("editor_opened", "missing_birthdate", today, 2),
        ("editor_opened", "missing_genre", today, 1),
        ("editor_succeeded", "missing_birthdate", today, 1),
    ]


def test_database_recorder_prunes_rows_outside_retention(temp_db):
    reset_edit_event_recorder()
    old_date = (
        datetime.now(timezone.utc).date() - timedelta(days=100)
    ).isoformat()

    record_edit_event("editor_opened", "missing_birthdate")
    conn = sqlite3.connect(temp_db)
    conn.execute(
        """
        INSERT INTO edit_funnel_analytics_daily (
            event, task_type, metric_date, event_count
        ) VALUES (?, ?, ?, ?)
        """,
        ("editor_failed", "missing_birthdate", old_date, 7),
    )
    conn.commit()
    conn.close()

    record_edit_event("editor_cancelled", "missing_birthdate")

    conn = sqlite3.connect(temp_db)
    remaining = conn.execute(
        "SELECT COUNT(*) FROM edit_funnel_analytics_daily "
        "WHERE metric_date = ?",
        (old_date,),
    ).fetchone()[0]
    stored_events = {
        row[0]
        for row in conn.execute(
            "SELECT DISTINCT event FROM edit_funnel_analytics_daily"
        ).fetchall()
    }
    conn.close()

    assert remaining == 0
    assert stored_events == {"editor_opened", "editor_cancelled"}


def test_editor_event_route_records_all_validated_events(client):
    recorder = FakeEditEventRecorder()
    set_edit_event_recorder(recorder)

    for event_name in EDIT_FUNNEL_EVENTS:
        response = client.post(
            "/api/tasks/editor-events",
            json={"event": event_name, "taskType": "missing_genre"},
        )
        assert response.status_code == 204

    assert recorder.events == [
        {"event": event_name, "taskType": "missing_genre"}
        for event_name in EDIT_FUNNEL_EVENTS
    ]


def test_editor_event_route_rejects_private_content_without_recording(client):
    recorder = FakeEditEventRecorder()
    set_edit_event_recorder(recorder)

    response = client.post(
        "/api/tasks/editor-events",
        json={
            "event": "editor_submitted",
            "taskType": "missing_description",
            "label": "Private label text",
            "hint": "Private hint text",
            "username": "Example Editor",
        },
    )

    assert response.status_code == 400
    assert "Unexpected edit analytics field" in response.get_json()["error"]
    assert b"Private label text" not in response.data
    assert b"Private hint text" not in response.data
    assert b"Example Editor" not in response.data
    assert recorder.events == []

    invalid_json = client.post(
        "/api/tasks/editor-events",
        json=["editor_opened", "missing_birthdate"],
    )
    assert invalid_json.status_code == 400
    assert recorder.events == []


def test_editor_event_route_uses_default_database_recorder(client, temp_db):
    reset_edit_event_recorder()

    response = client.post(
        "/api/tasks/editor-events",
        json={"event": "editor_opened", "taskType": "missing_birthdate"},
    )

    assert response.status_code == 204
    conn = sqlite3.connect(temp_db)
    rows = conn.execute(
        "SELECT event, task_type, event_count "
        "FROM edit_funnel_analytics_daily"
    ).fetchall()
    conn.close()
    assert rows == [("editor_opened", "missing_birthdate", 1)]
