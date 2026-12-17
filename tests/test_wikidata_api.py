import pytest

from utils import wikidata_api


class FakeResponse:
    def __init__(self, status_code, entities=None):
        self.status_code = status_code
        self._entities = entities or {}
        self.text = "error"

    def json(self):
        return {"entities": self._entities}


def test_get_entities_batches_fifty_ids_and_dedupes(monkeypatch):
    calls = []

    props = []

    def fake_get(url, params, headers, timeout):
        calls.append(params["ids"].split("|"))
        props.append(params["props"])
        return FakeResponse(200, {
            qid: {"id": qid, "claims": {}} for qid in params["ids"].split("|")
        })

    monkeypatch.setattr(wikidata_api.requests, "get", fake_get)

    qids = [f"Q{i}" for i in range(60)] + ["Q1"]
    entities = wikidata_api.get_entities(qids)

    assert [len(batch) for batch in calls] == [50, 10]
    assert all("labels" in value and "info" in value for value in props)
    assert len(entities) == 60
    assert entities["Q59"]["id"] == "Q59"


def test_get_entities_skips_missing_items(monkeypatch):
    monkeypatch.setattr(
        wikidata_api.requests, "get",
        lambda url, params, headers, timeout: FakeResponse(200, {
            "Q1": {"id": "Q1"},
            "Q2": {"id": "Q2", "missing": ""},
        }),
    )

    entities = wikidata_api.get_entities(["Q1", "Q2"])

    assert list(entities) == ["Q1"]


def test_get_entities_retries_rate_limits(monkeypatch):
    responses = [FakeResponse(429), FakeResponse(200, {"Q1": {"id": "Q1"}})]
    calls = []

    def fake_get(url, params, headers, timeout):
        calls.append(url)
        return responses.pop(0)

    monkeypatch.setattr(wikidata_api.requests, "get", fake_get)
    monkeypatch.setattr(wikidata_api.time, "sleep", lambda seconds: None)

    entities = wikidata_api.get_entities(["Q1"])

    assert entities["Q1"]["id"] == "Q1"
    assert len(calls) == 2


def test_get_entities_raises_after_repeated_failures(monkeypatch):
    monkeypatch.setattr(
        wikidata_api.requests, "get",
        lambda url, params, headers, timeout: FakeResponse(500),
    )
    monkeypatch.setattr(wikidata_api.time, "sleep", lambda seconds: None)

    with pytest.raises(wikidata_api.WikidataApiError):
        wikidata_api.get_entities(["Q1"])
