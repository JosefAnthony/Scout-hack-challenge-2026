import re
import time

import pytest

from routes import task_detail as task_detail_routes
from routes import tasks as task_routes
from services import validation_service
from services.task_edit_service import relevant_state
from utils.wikidata_api import WikidataApiError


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
    with flask_app.app.test_client() as test_client:
        yield test_client


def _entity(revision, *, claims=None, descriptions=None, labels=None):
    return {
        "id": "Q42",
        "lastrevid": revision,
        "claims": claims or {},
        "descriptions": descriptions or {},
        "labels": labels or {
            "en": {"value": "Original label"},
            "mul": {"value": "Original label"},
        },
    }


def _claim(value, statement_id="Q42$statement-1", references=0):
    return {
        "id": statement_id,
        "mainsnak": {
            "property": "P569",
            "datavalue": {"value": {"time": value}},
        },
        "references": [{} for _ in range(references)],
    }


def _mock_entities(monkeypatch, entities, error=None):
    def fake_get_entities(qids, **kwargs):
        if error is not None:
            raise error
        return {
            qid: entities[qid]
            for qid in qids
            if qid in entities
        }

    monkeypatch.setattr(task_routes, "get_entities", fake_get_entities)


def _csrf_token(client):
    response = client.get("/")
    assert response.status_code == 200
    match = re.search(
        r'<meta name="csrf-token" content="([^"]+)"',
        response.get_data(as_text=True),
    )
    assert match
    return match.group(1)


def _set_baseline(client, qid, task_type, entity, language=None):
    with client.session_transaction() as session:
        session["inline_edit_baselines"] = {
            f"{qid}:{task_type}": {
                "revision": entity["lastrevid"],
                "state": relevant_state(task_type, entity, language),
                "capturedAt": time.time(),
            }
        }


def _post_edit(client, token, *, task_type="missing_birthdate", **extra):
    payload = {
        "qid": "Q42",
        "taskType": task_type,
        "changes": {
            "label": "Edited label",
            "action": "Edited action",
            "hint": "Edited hint",
        },
    }
    payload.update(extra)
    return client.post(
        "/api/tasks/edits",
        json=payload,
        headers={"X-CSRF-Token": token},
    )


def test_matching_revision_is_saved(client, monkeypatch):
    entity = _entity(100)
    _mock_entities(monkeypatch, {"Q42": entity})
    _set_baseline(client, "Q42", "missing_birthdate", entity)
    token = _csrf_token(client)

    response = _post_edit(client, token)

    assert response.status_code == 200
    assert response.get_json() == {
        "status": "saved",
        "qid": "Q42",
        "taskType": "missing_birthdate",
    }


def test_unrelated_revision_change_is_saved(client, monkeypatch):
    base = _entity(100)
    current = _entity(101, labels={"en": {"value": "Renamed label"}})
    _mock_entities(monkeypatch, {"Q42": current})
    _set_baseline(client, "Q42", "missing_birthdate", base)
    token = _csrf_token(client)

    response = _post_edit(client, token)

    assert response.status_code == 200
    assert response.get_json()["status"] == "saved"


def test_target_statement_change_after_editor_opened_conflicts(client, monkeypatch):
    base_statement = _claim("+1980-01-01T00:00:00Z", references=0)
    base_statement["mainsnak"]["property"] = "P27"
    current_statement = _claim("+1990-01-01T00:00:00Z", references=0)
    current_statement["mainsnak"]["property"] = "P27"
    base = _entity(100, claims={"P27": [base_statement]})
    current = _entity(101, claims={"P27": [current_statement]})
    _mock_entities(monkeypatch, {"Q42": current})
    _set_baseline(client, "Q42", "missing_reference", base)
    token = _csrf_token(client)

    response = _post_edit(client, token, task_type="missing_reference")
    body = response.get_json()

    assert response.status_code == 409
    assert body["status"] == "conflict"
    assert body["code"] == "edit_conflict"
    assert body["conflict"] is True
    assert body["baseRevision"] == 100
    assert body["currentRevision"] == 101
    assert body["relevantChanges"] == ["target_state_changed"]
    assert body["target"]["property"] == "P27"
    assert body["task"]["qid"] == "Q42"
    assert body["entity"]["lastrevid"] == 101


def test_concurrent_reference_addition_is_already_resolved(client, monkeypatch):
    statement = _claim("+1980-01-01T00:00:00Z", references=0)
    statement["mainsnak"]["property"] = "P27"
    base = _entity(100, claims={"P27": [statement]})
    referenced = _claim("+1980-01-01T00:00:00Z", references=1)
    referenced["mainsnak"]["property"] = "P27"
    current = _entity(101, claims={"P27": [referenced]})
    _mock_entities(monkeypatch, {"Q42": current})
    _set_baseline(client, "Q42", "missing_reference", base)
    token = _csrf_token(client)

    response = _post_edit(client, token, task_type="missing_reference")
    body = response.get_json()

    assert response.status_code == 409
    assert body["status"] == "already_resolved"
    assert body["relevantChanges"] == ["target_resolved"]
    assert body["target"]["property"] == "P27"


def test_concurrent_description_addition_is_already_resolved(
    client,
    monkeypatch,
):
    base = _entity(100)
    current = _entity(101, descriptions={"en": {"value": "A musician"}})
    _mock_entities(monkeypatch, {"Q42": current})
    _set_baseline(client, "Q42", "missing_description", base, "en")
    token = _csrf_token(client)

    response = _post_edit(
        client,
        token,
        task_type="missing_description",
        changes={"language": "en", "description": "Edited description"},
    )
    body = response.get_json()

    assert response.status_code == 409
    assert body["status"] == "already_resolved"
    assert body["target"]["kind"] == "missing_description"
    assert body["task"]["description"] == "A musician"


def test_request_base_revision_mismatch_without_stored_state_conflicts(
    client,
    monkeypatch,
):
    _mock_entities(monkeypatch, {"Q42": _entity(101)})
    token = _csrf_token(client)

    response = _post_edit(client, token, baseRevision=100)
    body = response.get_json()

    assert response.status_code == 409
    assert body["status"] == "conflict"
    assert body["relevantChanges"] == ["revision_mismatch"]


def test_missing_base_revision_fails_open(client, monkeypatch):
    _mock_entities(monkeypatch, {"Q42": _entity(101)})
    token = _csrf_token(client)

    response = _post_edit(client, token)

    assert response.status_code == 200
    assert response.get_json()["status"] == "saved"


def test_entity_api_failure_fails_open(client, monkeypatch):
    entity = _entity(100)
    _mock_entities(
        monkeypatch,
        {},
        error=WikidataApiError("Wikidata API unavailable"),
    )
    _set_baseline(client, "Q42", "missing_birthdate", entity)
    token = _csrf_token(client)

    response = _post_edit(client, token)

    assert response.status_code == 200
    assert response.get_json()["status"] == "saved"


def test_entity_endpoint_captures_base_revision(client, monkeypatch):
    entity = _entity(250)
    _mock_entities(monkeypatch, {"Q42": entity})

    response = client.get("/api/tasks/entities/Q42?taskType=missing_birthdate")

    assert response.status_code == 200
    with client.session_transaction() as session:
        baseline = session["inline_edit_baselines"]["Q42:missing_birthdate"]
    assert baseline["revision"] == 250
    assert baseline["state"]["gapOpen"] is True
    assert baseline["state"]["property"] == "P569"


def test_task_detail_captures_base_revision(client, monkeypatch):
    entity = _entity(275)

    def fake_get_entities(qids, **kwargs):
        return {"Q42": entity} if "Q42" in qids else {}

    monkeypatch.setattr(task_detail_routes, "get_entities", fake_get_entities)

    response = client.get("/tasks/Q42/missing_birthdate")

    assert response.status_code == 200
    with client.session_transaction() as session:
        baseline = session["inline_edit_baselines"]["Q42:missing_birthdate"]
    assert baseline["revision"] == 275


def test_task_validation_reports_entity_baseline(monkeypatch):
    entity = _entity(300)

    def fake_get_entities(qids, **kwargs):
        return {"Q42": entity} if "Q42" in qids else {}

    monkeypatch.setattr(validation_service, "get_entities", fake_get_entities)
    task = {"qid": "Q42", "taskType": "missing_birthdate", "label": "Q42"}

    open_tasks, resolved, metadata = validation_service.filter_open_tasks(
        [task],
        return_metadata=True,
    )

    assert len(open_tasks) == 1
    assert resolved == []
    assert metadata["entityBaselines"]["Q42:missing_birthdate"]["revision"] == 300
