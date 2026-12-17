import re

import pytest

from routes import tasks as tasks_routes
from services import property_catalog
from services import task_edit_service
from services.edit_service import (
    SUPPORTED_TASK_TYPES,
    FakeTaskEditService,
    InlineEditValidationError,
    build_edit_payload,
    execute_inline_edit,
    parse_inline_edit_request,
    validate_inline_edit_request,
)
from services.property_catalog import (
    get_property,
    property_applies_to_topic,
    property_task_types,
    validate_selection,
)
from services.translations import TRANSLATION_CATALOGS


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


def _changes(task_type):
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


def _payload(task_type="missing_birthdate", **overrides):
    payload = {
        "qid": "Q42",
        "taskType": task_type,
        "expectedLabel": "Original Label",
        "changes": _changes(task_type),
    }
    payload.update(overrides)
    return payload


def _csrf_token(client):
    response = client.get("/")
    assert response.status_code == 200
    match = re.search(
        r'<meta name="csrf-token" content="([^"]+)"',
        response.get_data(as_text=True),
    )
    assert match
    return match.group(1)


def _post_edit(client, token, payload):
    return client.post(
        "/api/tasks/edits",
        json=payload,
        headers={"X-CSRF-Token": token},
    )


@pytest.mark.parametrize(
    "qid",
    ["Q1", "Q42", " Q123 ", "Q1234567890123456789"],
)
def test_valid_wikidata_qids_are_accepted(qid):
    request = parse_inline_edit_request(_payload(qid=qid))
    assert request.qid == qid.strip()


@pytest.mark.parametrize(
    "qid",
    [
        None,
        42,
        "",
        "   ",
        "Q",
        "Q0",
        "Q01",
        "Q-1",
        "q42",
        "P42",
        "Q42x",
        "Q12345678901234567890",
    ],
)
def test_invalid_wikidata_qids_are_rejected(qid):
    fake = FakeTaskEditService()
    with pytest.raises(InlineEditValidationError) as exc_info:
        execute_inline_edit(_payload(qid=qid), fake)

    error = exc_info.value
    assert error.status_code == 400
    assert error.code == "validation_error"
    assert error.outcome == "not_applied"
    assert error.retryable is True
    assert error.field_errors == {"qid": "Invalid qid."}
    assert error.field_error_codes == {"qid": "qid_invalid"}
    assert fake.calls == []


@pytest.mark.parametrize(
    "task_type",
    ["missing_award", "any", "unknown_task", "Missing_Birthdate", ""],
)
def test_unknown_and_non_concrete_task_types_are_rejected(task_type):
    fake = FakeTaskEditService()
    with pytest.raises(InlineEditValidationError) as exc_info:
        execute_inline_edit(_payload(task_type=task_type), fake)

    error = exc_info.value
    assert error.field_errors == {"taskType": "Invalid taskType."}
    assert error.field_error_codes == {"taskType": "task_type_invalid"}
    assert fake.calls == []


def test_topic_applicability_reuses_property_catalog_rules():
    for task_type in SUPPORTED_TASK_TYPES:
        assert property_applies_to_topic(task_type, "musicians") is True
        payload = _payload(task_type, topic=" musicians ")
        request = parse_inline_edit_request(payload)
        assert request.topic == "musicians"
        edit_payload = build_edit_payload(request)
        assert edit_payload["topic"] == "musicians"
        assert validate_inline_edit_request(payload)["topic"] == "musicians"
        assert (
            validate_inline_edit_request(payload)["taskType"]
            == task_type
        )

    assert validate_selection("all", "missing_genre") is None
    all_topics = parse_inline_edit_request(
        _payload("missing_genre", topic="all")
    )
    assert all_topics.topic == "all"


def test_non_applicable_task_type_and_topic_is_rejected_with_catalog_message():
    fake = FakeTaskEditService()
    with pytest.raises(ValueError) as catalog_error:
        validate_selection("writers", "missing_genre")
    with pytest.raises(InlineEditValidationError) as exc_info:
        execute_inline_edit(
            _payload("missing_genre", topic="writers"),
            fake,
        )

    error = exc_info.value
    assert error.status_code == 400
    assert error.code == "validation_error"
    assert error.field_errors == {
        "taskType": str(catalog_error.value),
    }
    assert error.field_error_codes == {
        "taskType": "task_type_not_applicable",
    }
    assert "does not apply to topic 'writers'" in (
        error.field_errors["taskType"]
    )
    assert fake.calls == []


@pytest.mark.parametrize(
    "topic",
    ["astronauts", "unknown-topic", "not a topic"],
)
def test_unknown_topics_are_rejected(topic):
    fake = FakeTaskEditService()
    with pytest.raises(InlineEditValidationError) as exc_info:
        execute_inline_edit(_payload(topic=topic), fake)

    error = exc_info.value
    assert set(error.field_errors) == {"topic"}
    assert error.field_errors["topic"].startswith("Unknown topic:")
    assert error.field_error_codes == {"topic": "topic_invalid"}
    assert fake.calls == []


@pytest.mark.parametrize("topic", [123, "", "   ", ["musicians"]])
def test_malformed_topics_are_rejected(topic):
    fake = FakeTaskEditService()
    with pytest.raises(InlineEditValidationError) as exc_info:
        execute_inline_edit(_payload(topic=topic), fake)

    error = exc_info.value
    assert error.field_errors == {"topic": "Invalid topic."}
    assert error.field_error_codes == {"topic": "topic_invalid"}
    assert fake.calls == []


def test_property_identifiers_and_labels_match_catalog_properties():
    for task_type in SUPPORTED_TASK_TYPES:
        property_def = get_property(task_type)
        assert property_def is not None
        identifiers = [
            property_def.property_id,
            property_def.display_label,
            property_def.label,
            property_def.property_id.lower(),
        ]
        for identifier in identifiers:
            assert identifier
            request = parse_inline_edit_request(
                _payload(task_type, property=identifier)
            )
            assert request.property == identifier
            built = build_edit_payload(request)
            assert built["property"] == identifier
            assert built["taskType"] == task_type


def test_property_aliases_are_validated_against_the_task_type():
    for alias in ("propertyId", "property_id"):
        request = parse_inline_edit_request(
            _payload("missing_genre", **{alias: "P136"})
        )
        assert request.property == "P136"
        assert build_edit_payload(request)["property"] == "P136"

    description = parse_inline_edit_request(
        _payload("missing_description", propertyId="schema:description")
    )
    assert description.property == "schema:description"


def test_known_property_for_another_task_type_is_rejected():
    fake = FakeTaskEditService()
    with pytest.raises(InlineEditValidationError) as exc_info:
        execute_inline_edit(
            _payload("missing_genre", property="P569"),
            fake,
        )

    error = exc_info.value
    assert error.field_errors == {
        "taskType": (
            "Task type 'missing_genre' does not apply to property 'P569'."
        )
    }
    assert error.field_error_codes == {
        "taskType": "task_type_not_applicable",
    }
    assert fake.calls == []

    with pytest.raises(InlineEditValidationError) as exc_info:
        execute_inline_edit(
            _payload("missing_birthdate", property="Genre (P136)"),
            fake,
        )
    assert "does not apply to property 'Genre (P136)'" in (
        exc_info.value.field_errors["taskType"]
    )
    assert fake.calls == []


@pytest.mark.parametrize(
    "property_value",
    ["P999", "not-a-property", 123, "", "   ", ["P136"]],
)
def test_unknown_or_malformed_properties_are_rejected(property_value):
    fake = FakeTaskEditService()
    with pytest.raises(InlineEditValidationError) as exc_info:
        execute_inline_edit(
            _payload("missing_genre", property=property_value),
            fake,
        )

    error = exc_info.value
    assert error.field_errors == {"property": "Invalid property."}
    assert error.field_error_codes == {"property": "property_invalid"}
    assert fake.calls == []


def test_invalid_task_identity_never_calls_service_or_wikidata_api(
    monkeypatch,
):
    import utils.fetcher as fetcher
    import utils.wikidata_api as wikidata_api

    def forbidden(*args, **kwargs):
        raise AssertionError("Wikidata API must not be called")

    monkeypatch.setattr(wikidata_api, "get_entities", forbidden)
    monkeypatch.setattr(fetcher, "run_query", forbidden)
    fake = FakeTaskEditService()
    invalid_payloads = [
        _payload(qid="not-a-qid"),
        _payload(task_type="missing_award"),
        _payload("missing_genre", topic="writers"),
        _payload("missing_genre", property="P569"),
    ]
    for payload in invalid_payloads:
        with pytest.raises(InlineEditValidationError):
            execute_inline_edit(payload, fake)
    assert fake.calls == []


def test_edit_route_rejects_invalid_identities_with_structured_400(client):
    fake = FakeTaskEditService()
    client.application.config["TASK_EDIT_SERVICE"] = fake
    token = _csrf_token(client)

    cases = [
        (
            _payload(qid="not-a-qid"),
            "qid",
            "qid_invalid",
            "Invalid qid.",
        ),
        (
            _payload(qid="Q0"),
            "qid",
            "qid_invalid",
            "Invalid qid.",
        ),
        (
            _payload(task_type="missing_award"),
            "taskType",
            "task_type_invalid",
            "Invalid taskType.",
        ),
        (
            _payload(task_type="any"),
            "taskType",
            "task_type_invalid",
            "Invalid taskType.",
        ),
        (
            _payload(topic="astronauts"),
            "topic",
            "topic_invalid",
            None,
        ),
        (
            _payload("missing_genre", topic="writers"),
            "taskType",
            "task_type_not_applicable",
            None,
        ),
        (
            _payload("missing_genre", property="P569"),
            "taskType",
            "task_type_not_applicable",
            None,
        ),
        (
            _payload(property="P999"),
            "property",
            "property_invalid",
            "Invalid property.",
        ),
    ]

    catalog = TRANSLATION_CATALOGS["en"]
    for payload, field, code, expected_message in cases:
        response = _post_edit(client, token, payload)
        assert response.status_code == 400
        body = response.get_json()
        assert body["code"] == "validation_error"
        assert body["outcome"] == "not_applied"
        assert body["retryable"] is True
        assert field in body["fieldErrors"]
        assert body["error"] == body["fieldErrors"][field]
        assert body["fieldErrorCodes"] == {field: code}
        if expected_message is not None:
            assert body["fieldErrors"][field] == expected_message
        else:
            assert body["fieldErrors"][field]
        assert f"field_errors.{code}" in catalog
    assert fake.calls == []


def test_edit_route_accepts_valid_topic_and_property_for_all_task_types(
    client,
):
    token = _csrf_token(client)
    for task_type in SUPPORTED_TASK_TYPES:
        fake = FakeTaskEditService()
        client.application.config["TASK_EDIT_SERVICE"] = fake
        property_def = get_property(task_type)
        assert property_def is not None
        payload = _payload(
            task_type,
            topic="musicians",
            property=property_def.property_id,
        )

        response = _post_edit(client, token, payload)

        assert response.status_code == 200
        assert response.get_json() == {
            "status": "saved",
            "qid": "Q42",
            "taskType": task_type,
        }
        assert len(fake.calls) == 1
        assert fake.calls[0]["edit"]["topic"] == "musicians"
        assert (
            fake.calls[0]["edit"]["property"]
            == property_def.property_id
        )


def test_edit_route_rejects_invalid_identity_before_wikidata_calls(
    client,
    monkeypatch,
):
    import utils.fetcher as fetcher
    import utils.wikidata_api as wikidata_api

    def forbidden(*args, **kwargs):
        raise AssertionError("Wikidata API must not be called")

    monkeypatch.setattr(wikidata_api, "get_entities", forbidden)
    monkeypatch.setattr(tasks_routes, "get_entities", forbidden)
    monkeypatch.setattr(fetcher, "run_query", forbidden)
    fake = FakeTaskEditService()
    client.application.config["TASK_EDIT_SERVICE"] = fake
    token = _csrf_token(client)

    for payload in (
        _payload(qid="not-a-qid"),
        _payload(task_type="missing_award"),
        _payload("missing_genre", topic="writers"),
        _payload("missing_genre", property="P569"),
    ):
        response = _post_edit(client, token, payload)
        assert response.status_code == 400
        assert response.get_json()["code"] == "validation_error"
    assert fake.calls == []


def test_property_catalog_remains_the_source_of_all_supported_properties():
    assert set(SUPPORTED_TASK_TYPES) == set(
        property_task_types()
    )
    for task_type in SUPPORTED_TASK_TYPES:
        assert get_property(task_type) is not None
        assert property_catalog.is_property_implemented(task_type) is True
