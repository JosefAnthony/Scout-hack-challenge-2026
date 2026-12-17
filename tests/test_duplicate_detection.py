import re

import pytest

from services.duplicate_detection import detect_duplicate_edit, find_duplicate


def _statement(value, statement_id=None, references=None):
    statement = {
        "mainsnak": {"datavalue": {"value": value}},
        "references": references or [],
    }
    if statement_id:
        statement["id"] = statement_id
    return statement


def _reference(url):
    return {
        "snaks": {
            "P854": [{"datavalue": {"value": url}}],
        }
    }


def test_duplicate_claim_is_detected_before_write():
    entity = {
        "claims": {"P569": [_statement("2020-01-01")]},
    }

    result = find_duplicate(
        entity, "missing_birthdate", {"value": "2020-01-01"}
    )

    assert result == {
        "kind": "claim",
        "property": "P569",
        "value": "2020-01-01",
        "language": None,
        "message": "The requested claim is already present.",
    }


def test_existing_description_in_same_language_is_detected():
    entity = {
        "descriptions": {"en": {"value": "Nigerian musician"}},
    }

    result = find_duplicate(
        entity,
        "missing_description",
        {"description": "Nigerian musician", "language": "en"},
    )

    assert result is not None
    assert result["kind"] == "description"
    assert result["language"] == "en"
    assert result["value"] == "Nigerian musician"

    other_language = find_duplicate(
        entity,
        "missing_description",
        {"description": "Nigerian musician", "language": "fr"},
    )
    assert other_language is None


def test_duplicate_reference_url_on_statement_is_detected():
    entity = {
        "claims": {
            "P27": [
                _statement(
                    "Q856",
                    "Q42$A1",
                    [_reference("https://example.org/source")],
                )
            ],
        },
    }

    result = find_duplicate(
        entity,
        "missing_reference",
        {
            "referenceUrl": "https://example.org/source",
            "statementId": "Q42$A1",
        },
    )

    assert result is not None
    assert result["kind"] == "reference"
    assert result["property"] == "P27"
    assert result["value"] == "https://example.org/source"

    other_statement = find_duplicate(
        entity,
        "missing_reference",
        {
            "referenceUrl": "https://example.org/source",
            "statementId": "Q42$A2",
        },
    )
    assert other_statement is None


def test_detect_duplicate_edit_fetches_current_entity_and_returns_status():
    entity = {"claims": {"P569": [_statement("2020-01-01")]}}
    fetched = {}

    def fetcher(qids, props, languages):
        fetched["qids"] = qids
        fetched["props"] = props
        fetched["languages"] = languages
        return {"Q42": entity}

    result = detect_duplicate_edit(
        "Q42",
        "missing_birthdate",
        {"value": "2020-01-01"},
        fetcher=fetcher,
    )

    assert fetched == {
        "qids": ["Q42"],
        "props": "claims|descriptions",
        "languages": "en",
    }
    assert result is not None
    assert result["status"] == "already_present"
    assert result["qid"] == "Q42"
    assert result["taskType"] == "missing_birthdate"
    assert result["kind"] == "claim"


def test_detect_duplicate_edit_fails_open_when_entity_fetch_fails():
    def fetcher(*args, **kwargs):
        raise RuntimeError("API unavailable")

    result = detect_duplicate_edit(
        "Q42",
        "missing_birthdate",
        {"value": "2020-01-01"},
        fetcher=fetcher,
    )

    assert result is None


def test_detect_duplicate_edit_skips_fetch_without_comparable_value():
    def fetcher(*args, **kwargs):
        raise AssertionError("Wikidata fetch attempted without a comparable value")

    result = detect_duplicate_edit(
        "Q42",
        "missing_birthdate",
        {"label": "Updated label", "action": "Updated action"},
        fetcher=fetcher,
    )

    assert result is None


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


def _csrf_token(client):
    response = client.get("/")
    assert response.status_code == 200
    match = re.search(
        r'<meta name="csrf-token" content="([^"]+)"',
        response.get_data(as_text=True),
    )
    assert match
    return match.group(1)


def test_edit_endpoint_returns_already_present_without_writing(client, monkeypatch):
    import routes.tasks as task_routes

    duplicate = {
        "status": "already_present",
        "qid": "Q42",
        "taskType": "missing_birthdate",
        "kind": "claim",
        "property": "P569",
        "value": "2020-01-01",
        "language": None,
        "message": "The requested claim is already present.",
    }
    monkeypatch.setattr(
        task_routes, "detect_duplicate_edit", lambda *args, **kwargs: duplicate
    )

    def unexpected_write(edit):
        raise AssertionError("Wikidata write attempted for a duplicate")

    monkeypatch.setattr(task_routes, "apply_inline_edit", unexpected_write)

    response = client.post(
        "/api/tasks/edits",
        json={
            "qid": "Q42",
            "taskType": "missing_birthdate",
            "changes": {"value": "2020-01-01"},
        },
        headers={"X-CSRF-Token": _csrf_token(client)},
    )

    assert response.status_code == 200
    assert response.get_json() == duplicate
