import pytest

from services import validation_service as validation
from utils.wikidata_api import WikidataApiError


@pytest.fixture(autouse=True)
def clean_memo():
    validation.clear_memo()
    yield
    validation.clear_memo()


def task(qid="Q1", task_type="missing_birthdate"):
    return {"qid": qid, "taskType": task_type}


def test_gap_is_open_for_each_task_type():
    entity = {
        "claims": {
            "P136": [{}],
            "P27": [
                {"references": [{}]},
                {"references": []},
            ],
        },
        "descriptions": {"en": {"value": "A person"}},
    }

    assert validation.gap_is_open(task(task_type="missing_birthdate"), entity) is True
    assert validation.gap_is_open(task(task_type="missing_genre"), entity) is False
    assert validation.gap_is_open(task(task_type="missing_description"), entity) is False
    assert validation.gap_is_open(task(task_type="missing_reference"), entity) is True


def test_missing_reference_stays_closed_when_all_statements_are_sourced():
    entity = {"claims": {"P27": [{"references": [{}]}]}}
    assert validation.gap_is_open(task(task_type="missing_reference"), entity) is False


def test_filter_open_tasks_hydrates_english_labels(monkeypatch):
    monkeypatch.setattr(validation, "get_entities", lambda qids: {
        "Q1": {
            "claims": {},
            "labels": {"en": {"value": "Ada Lovelace"}},
        },
    })

    open_tasks, resolved = validation.filter_open_tasks([task("Q1")])

    assert open_tasks[0]["label"] == "Ada Lovelace"
    assert resolved == []


def test_missing_label_falls_back_to_the_qid(monkeypatch):
    monkeypatch.setattr(validation, "get_entities", lambda qids: {
        "Q1": {"claims": {}},
    })

    open_tasks, _ = validation.filter_open_tasks([
        {"qid": "Q1", "taskType": "missing_birthdate", "label": "No label"}
    ])

    assert open_tasks[0]["label"] == "Q1"


def test_qid_placeholder_is_hydrated_on_the_next_check(monkeypatch):
    monkeypatch.setattr(validation, "get_entities", lambda qids: {
        "Q1": {
            "claims": {},
            "labels": {"en": {"value": "Ada Lovelace"}},
        },
    })

    open_tasks, _ = validation.filter_open_tasks([
        {"qid": "Q1", "taskType": "missing_birthdate", "label": "Q1"}
    ])

    assert open_tasks[0]["label"] == "Ada Lovelace"


def test_filter_open_tasks_keeps_open_and_drops_resolved(monkeypatch):
    monkeypatch.setattr(validation, "get_entities", lambda qids: {
        "Q1": {"claims": {}},
        "Q2": {"claims": {"P569": [{}]}},
    })

    tasks = [task("Q1"), task("Q2")]
    open_tasks, resolved = validation.filter_open_tasks(tasks)

    assert [t["qid"] for t in open_tasks] == ["Q1"]
    assert resolved == [("Q2", "missing_birthdate")]


def test_filter_open_tasks_batches_unique_qids(monkeypatch):
    seen = {}

    def fake_get_entities(qids):
        seen["qids"] = qids
        return {}

    monkeypatch.setattr(validation, "get_entities", fake_get_entities)
    validation.filter_open_tasks([task("Q1"), task("Q2"), task("Q1")])

    assert seen["qids"] == ["Q1", "Q2"]


def test_filter_open_tasks_memoizes_for_the_page(monkeypatch):
    calls = []

    def fake_get_entities(qids):
        calls.append(list(qids))
        return {qid: {"claims": {}} for qid in qids}

    monkeypatch.setattr(validation, "get_entities", fake_get_entities)

    validation.filter_open_tasks([task("Q1")], memoized=True)
    validation.filter_open_tasks([task("Q1")], memoized=True)

    assert len(calls) == 1

    validation.clear_memo()
    validation.filter_open_tasks([task("Q1")], memoized=True)
    assert len(calls) == 2


def test_validation_failure_fails_open(monkeypatch):
    def failing(qids):
        raise WikidataApiError("API down")

    monkeypatch.setattr(validation, "get_entities", failing)

    tasks = [task("Q1"), task("Q2")]
    open_tasks, resolved = validation.filter_open_tasks(tasks)

    assert [t["qid"] for t in open_tasks] == ["Q1", "Q2"]
    assert resolved == []


def test_missing_entity_is_treated_as_unknown_not_resolved(monkeypatch):
    monkeypatch.setattr(validation, "get_entities", lambda qids: {})

    open_tasks, resolved = validation.filter_open_tasks([task("Q1")])

    assert [t["qid"] for t in open_tasks] == ["Q1"]
    assert resolved == []
