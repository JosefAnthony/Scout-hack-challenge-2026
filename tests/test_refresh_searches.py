import refresh_searches


def test_warm_search_stores_a_complete_search_payload(temp_db, monkeypatch):
    captured = {}

    binding = {
        "item": {"value": "http://www.wikidata.org/entity/Q42"},
        "itemLabel": {"value": "Example Person"},
        "topicName": {"value": "musicians"},
        "taskType": {"value": "missing_birthdate"},
    }

    monkeypatch.setattr(refresh_searches, "run_query", lambda q: [binding])
    monkeypatch.setattr(
        refresh_searches,
        "save_search",
        lambda key, payload: captured.update(key=key, payload=payload),
    )

    assert refresh_searches.warm_search("africa", "all", "any") is True
    assert captured["key"] == "Africa|all|any|"
    assert captured["payload"]["total"] == 1
    assert captured["payload"]["sampled"] is True
    assert captured["payload"]["capped"] is False


def test_warm_search_keeps_the_previous_cache_when_wdqs_fails(temp_db, monkeypatch):
    from utils.fetcher import FetchError

    def failing(q):
        raise FetchError("WDQS down")

    monkeypatch.setattr(refresh_searches, "run_query", failing)

    assert refresh_searches.warm_search("africa", "all", "any") is False
