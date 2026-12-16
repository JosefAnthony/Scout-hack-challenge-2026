import logging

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
    assert validation.gap_is_open(
        task(task_type="missing_place_of_birth"), entity
    ) is True


def test_place_of_birth_gap_closes_when_claim_is_present():
    assert validation.gap_is_open(
        task(task_type="missing_place_of_birth"),
        {"claims": {}},
    ) is True
    assert validation.gap_is_open(
        task(task_type="missing_place_of_birth"),
        {"claims": {"P19": [{}]}},
    ) is False


def test_filter_open_tasks_validates_place_of_birth_from_api_response(monkeypatch):
    monkeypatch.setattr(validation, "get_entities", lambda qids, **_: {
        "Q1": {"claims": {}, "labels": {"en": {"value": "Person One"}}},
        "Q2": {"claims": {"P19": [{}]}, "labels": {"en": {"value": "Person Two"}}},
    })

    open_tasks, resolved = validation.filter_open_tasks([
        task("Q1", "missing_place_of_birth"),
        task("Q2", "missing_place_of_birth"),
    ], language="en")

    assert [item["qid"] for item in open_tasks] == ["Q1"]
    assert resolved == [("Q2", "missing_place_of_birth")]


def test_missing_reference_stays_closed_when_all_statements_are_sourced():
    entity = {"claims": {"P27": [{"references": [{}]}]}}
    assert validation.gap_is_open(task(task_type="missing_reference"), entity) is False


def test_filter_open_tasks_hydrates_english_labels(monkeypatch):
    monkeypatch.setattr(validation, "get_entities", lambda qids, **_: {
        "Q1": {
            "claims": {},
            "labels": {"en": {"value": "Ada Lovelace"}},
        },
    })

    open_tasks, resolved = validation.filter_open_tasks([task("Q1")])

    assert open_tasks[0]["label"] == "Ada Lovelace"
    assert resolved == []


def test_missing_label_falls_back_to_the_qid(monkeypatch):
    monkeypatch.setattr(validation, "get_entities", lambda qids, **_: {
        "Q1": {"claims": {}},
    })

    open_tasks, _ = validation.filter_open_tasks([
        {"qid": "Q1", "taskType": "missing_birthdate", "label": "No label"}
    ])

    assert open_tasks[0]["label"] == "Q1"


def test_qid_placeholder_is_hydrated_on_the_next_check(monkeypatch):
    monkeypatch.setattr(validation, "get_entities", lambda qids, **_: {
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
    monkeypatch.setattr(validation, "get_entities", lambda qids, **_: {
        "Q1": {"claims": {}},
        "Q2": {"claims": {"P569": [{}]}},
    })

    tasks = [task("Q1"), task("Q2")]
    open_tasks, resolved = validation.filter_open_tasks(tasks)

    assert [t["qid"] for t in open_tasks] == ["Q1"]
    assert resolved == [("Q2", "missing_birthdate")]


def test_filter_open_tasks_batches_unique_qids(monkeypatch):
    seen = {}

    def fake_get_entities(qids, **_):
        seen["qids"] = qids
        return {}

    monkeypatch.setattr(validation, "get_entities", fake_get_entities)
    validation.filter_open_tasks([task("Q1"), task("Q2"), task("Q1")])

    assert seen["qids"] == ["Q1", "Q2"]


def test_filter_open_tasks_memoizes_for_the_page(monkeypatch):
    calls = []

    def fake_get_entities(qids, **_):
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
    def failing(qids, **_):
        raise WikidataApiError("API down")

    monkeypatch.setattr(validation, "get_entities", failing)

    tasks = [task("Q1"), task("Q2")]
    open_tasks, resolved = validation.filter_open_tasks(tasks)

    assert [t["qid"] for t in open_tasks] == ["Q1", "Q2"]
    assert resolved == []


def test_missing_entity_is_treated_as_unknown_not_resolved(monkeypatch):
    monkeypatch.setattr(validation, "get_entities", lambda qids, **_: {})

    open_tasks, resolved = validation.filter_open_tasks([task("Q1")])

    assert [t["qid"] for t in open_tasks] == ["Q1"]
    assert resolved == []


def test_filter_open_tasks_reports_safe_fallback_metadata(monkeypatch):
    def failing(qids, **_):
        raise WikidataApiError("API down: private exception details")

    monkeypatch.setattr(validation, "get_entities", failing)

    open_tasks, resolved, metadata = validation.filter_open_tasks(
        [task("Q1")],
        return_metadata=True,
    )

    assert [t["qid"] for t in open_tasks] == ["Q1"]
    assert resolved == []
    assert metadata == {
        "labelHydrationFallback": True,
        "gapValidationFallback": True,
    }
    assert "private exception details" not in str(metadata)


def test_label_failure_does_not_report_gap_validation_failure(monkeypatch):
    now = validation.time.time()
    validation._memo[("Q1", "missing_birthdate", None)] = (now, True)

    def failing(qids, **_):
        raise WikidataApiError("API unavailable")

    monkeypatch.setattr(validation, "get_entities", failing)

    _, _, metadata = validation.filter_open_tasks(
        [task("Q1")],
        memoized=True,
        return_metadata=True,
    )

    assert metadata["labelHydrationFallback"] is True
    assert metadata["gapValidationFallback"] is False


def test_gap_failure_does_not_report_label_hydration_failure(monkeypatch):
    now = validation.time.time()
    validation._label_memo[("Q1", "en")] = (now, "Ada Lovelace", "en")

    def failing(qids, **_):
        raise WikidataApiError("API unavailable")

    monkeypatch.setattr(validation, "get_entities", failing)

    _, _, metadata = validation.filter_open_tasks(
        [task("Q1")],
        memoized=True,
        return_metadata=True,
    )

    assert metadata["gapValidationFallback"] is True
    assert metadata["labelHydrationFallback"] is False


def test_validation_failure_is_not_memoized_and_can_retry(monkeypatch):
    calls = []

    def failing(qids, **_):
        calls.append("fail")
        raise WikidataApiError("down")

    monkeypatch.setattr(validation, "get_entities", failing)

    open_tasks, _, metadata = validation.filter_open_tasks(
        [task("Q1")],
        memoized=True,
        return_metadata=True,
    )
    assert [t["qid"] for t in open_tasks] == ["Q1"]
    assert metadata["gapValidationFallback"] is True

    monkeypatch.setattr(
        validation,
        "get_entities",
        lambda qids, **_: {"Q1": {"claims": {"P569": [{}]}}},
    )
    open_tasks, resolved, metadata = validation.filter_open_tasks(
        [task("Q1")],
        memoized=True,
        return_metadata=True,
    )

    assert open_tasks == []
    assert resolved == [("Q1", "missing_birthdate")]
    assert metadata == {
        "labelHydrationFallback": False,
        "gapValidationFallback": False,
    }
    assert calls == ["fail"]


def test_validation_failure_logs_only_failure_class(caplog, monkeypatch):
    def failing(qids, **_):
        raise WikidataApiError("private exception details")

    monkeypatch.setattr(validation, "get_entities", failing)

    with caplog.at_level(logging.WARNING):
        validation.filter_open_tasks([task("Q1")], return_metadata=True)

    assert (
        "gap_validation_failed_open exception_type=WikidataApiError"
        in caplog.text
    )
    assert (
        "label_hydration_failed_open exception_type=WikidataApiError"
        in caplog.text
    )
    assert "private exception details" not in caplog.text


def test_localize_labels_reports_label_fallback_metadata(monkeypatch):
    def failing(qids, **_):
        raise RuntimeError("private label failure")

    monkeypatch.setattr(validation, "get_entities", failing)
    tasks = [{
        "qid": "Q1",
        "taskType": "missing_birthdate",
        "label": "Stored label",
    }]

    localized, metadata = validation.localize_labels(
        tasks,
        "sw",
        return_metadata=True,
    )

    assert localized is tasks
    assert localized[0]["label"] == "Stored label"
    assert metadata == {"labelHydrationFallback": True}
    assert "private label failure" not in str(metadata)
