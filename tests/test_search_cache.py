from datetime import datetime, timedelta, timezone

from services import cache_service


def test_search_keys_are_stable_and_distinguish_difficulties():
    assert cache_service.make_search_key("Africa", "all", "any") == (
        cache_service.make_search_key("Africa", "all", "any", None)
    )
    assert cache_service.make_search_key("Africa", "all", "any") != (
        cache_service.make_search_key("Africa", "all", "any", "beginner")
    )


def test_direct_search_keys_distinguish_limits_filters_and_languages():
    key = cache_service.make_direct_search_key(
        "Nigeria", "musicians", "missing_birthdate", None, 20, "en"
    )

    assert key.startswith("direct|")
    assert key != cache_service.make_direct_search_key(
        "Nigeria", "musicians", "missing_birthdate", None, 10, "en"
    )
    assert key != cache_service.make_direct_search_key(
        "Nigeria", "musicians", "missing_birthdate", "beginner", 20, "en"
    )
    assert key != cache_service.make_direct_search_key(
        "Nigeria", "musicians", "missing_birthdate", None, 20, "fr"
    )


def test_saved_search_is_returned_until_it_expires(temp_db):
    key = cache_service.make_search_key("Africa", "all", "any")
    payload = {"tasks": [{"qid": "Q1"}], "total": 1, "capped": False,
               "sampled": True}

    assert cache_service.get_cached_search(key, max_age_seconds=3600) is None

    cache_service.save_search(key, payload)
    assert cache_service.get_cached_search(key, max_age_seconds=3600) == payload

    old = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    cache_service.save_search(key, payload, fetched_at=old)
    assert cache_service.get_cached_search(key, max_age_seconds=3600) is None
    assert cache_service.get_cached_search(key, max_age_seconds=None) == payload


def test_saving_the_same_search_replaces_the_old_payload(temp_db):
    key = cache_service.make_search_key("Africa", "all", "any")

    cache_service.save_search(key, {"tasks": [{"qid": "Q1"}]})
    cache_service.save_search(key, {"tasks": [{"qid": "Q2"}]})

    assert cache_service.get_cached_search(key) == {"tasks": [{"qid": "Q2"}]}


def test_malformed_saved_payload_is_treated_as_a_miss(temp_db):
    from database.db import get_connection

    key = cache_service.make_search_key("Africa", "all", "any")
    cache_service.save_search(key, {"tasks": []})

    conn = get_connection()
    conn.execute(
        "UPDATE task_searches SET payload = ? WHERE search_key = ?",
        ("not json", key),
    )
    conn.commit()
    conn.close()

    assert cache_service.get_cached_search(key) is None
