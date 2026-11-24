import pytest

from services.sparql_builder import build_query


def test_query_contains_country_and_topic():
    query = build_query("nigeria", "musicians", "missing_birthdate")
    assert "wdt:P27 wd:Q1033" in query
    assert "wdt:P106 wd:Q639669" in query
    assert "MINUS { ?item wdt:P569 ?birthDate. }" in query
    assert "LIMIT 100" in query


def test_query_genre_filter():
    query = build_query("ghana", "musicians", "missing_genre")
    assert "MINUS { ?item wdt:P136 ?genre. }" in query


def test_query_description_filter():
    query = build_query("kenya", "politicians", "missing_description")
    assert "schema:description" in query
    assert "FILTER(!BOUND(?itemDescription))" in query


def test_query_reference_filter():
    query = build_query("nigeria", "writers", "missing_reference")
    assert "prov:wasDerivedFrom" in query


def test_query_africa_wide():
    query = build_query("africa", "writers", "missing_birthdate")
    assert "wdt:P27 ?ctry" in query
    assert "wdt:P30 wd:Q15" in query


@pytest.mark.parametrize("country,topic,task_type", [
    ("all", "writers", "missing_birthdate"),
    ("all", "all", "missing_birthdate"),
    ("nigeria", "all", "missing_description"),
    ("ghana", "writers", "any"),
    ("all", "all", "any"),
])
def test_query_supports_all_filter_options(country, topic, task_type):
    query = build_query(country, topic, task_type)

    assert "SELECT ?item ?itemLabel" in query
    assert "LIMIT 100" in query
    if country == "all":
        assert "wdt:P27" not in query
    if topic == "all":
        assert "?topicName" in query
    if task_type == "any":
        assert "?taskType" in query


def test_global_country_query_lists_worldwide_countries():
    from services.country_service import COUNTRIES_QUERY

    assert "wdt:P31 wd:Q3624078" in COUNTRIES_QUERY
    assert "wdt:P30 wd:Q15" not in COUNTRIES_QUERY


def test_all_supported_filter_combinations_build_queries():
    countries = ["all", "africa", "nigeria"]
    topics = ["all", "musicians", "writers", "politicians", "actors",
              "scientists", "women_scientists"]
    task_types = ["any", "missing_birthdate", "missing_genre",
                  "missing_description", "missing_reference"]

    for country in countries:
        for topic in topics:
            for task_type in task_types:
                query = build_query(country, topic, task_type)
                assert "SELECT ?item" in query
                assert "LIMIT 100" in query
                assert query.count("UNION") <= 6


def test_query_accepts_a_custom_limit():
    query = build_query("nigeria", "musicians", "missing_birthdate", limit=37)

    assert "LIMIT 37" in query
    assert "LIMIT 100" not in query


@pytest.mark.parametrize("limit", [0, -1, 101, "many"])
def test_query_rejects_an_invalid_limit(limit):
    with pytest.raises(ValueError, match="limit must be"):
        build_query("nigeria", "musicians", "missing_birthdate", limit=limit)


def test_query_accepts_qid_directly():
    query = build_query("Q114", "musicians", "missing_birthdate")
    assert "wdt:P27 wd:Q114" in query


def test_query_women_scientists_topic():
    query = build_query("africa", "women_scientists", "missing_description")
    assert "wdt:P106 wd:Q901" in query
    assert "wdt:P21 wd:Q6581097" in query


def test_unknown_topic_raises():
    with pytest.raises(ValueError, match="Unknown topic"):
        build_query("nigeria", "chefs", "missing_birthdate")


def test_unknown_task_type_raises():
    with pytest.raises(ValueError, match="Unknown task type"):
        build_query("nigeria", "musicians", "missing_shoe_size")


def test_unknown_country_raises():
    with pytest.raises(ValueError, match="Unknown country"):
        build_query("atlantis", "musicians", "missing_birthdate")
