import pytest

from database.db import ensure_schema, get_connection
from services.property_catalog import (
    PROPERTIES,
    property_applies_to_topic,
    property_task_types,
)
from services.sparql_builder import (
    CANDIDATE_WINDOW,
    MAX_QUERY_LIMIT,
    QUERY_LIMIT,
    build_query,
)


def test_query_contains_country_and_topic():
    query = build_query("nigeria", "musicians", "missing_birthdate")
    assert "wdt:P27 wd:Q1033" in query
    assert "wdt:P106 wd:Q639669" in query
    assert "FILTER NOT EXISTS { ?item wdt:P569 ?birthDate. }" in query
    assert "LIMIT 20" in query
    assert "MINUS" not in query
    assert "SERVICE wikibase:label" not in query
    assert "?itemLabel" not in query


def test_query_genre_filter():
    query = build_query("ghana", "musicians", "missing_genre")
    assert "FILTER NOT EXISTS { ?item wdt:P136 ?genre. }" in query


def test_query_patterns_follow_every_catalog_topic():
    from services.property_catalog import TOPICS

    for topic in TOPICS.values():
        query = build_query("nigeria", topic.key, "missing_birthdate")

        assert topic.occupation in query
        for pattern in topic.extra_patterns:
            assert pattern in query


def test_query_description_filter():
    query = build_query("kenya", "politicians", "missing_description")
    assert "schema:description" in query
    assert 'FILTER(LANG(?itemDescription) = "en")' in query
    assert "FILTER(!BOUND(?itemDescription))" not in query


def test_query_reference_filter():
    query = build_query("nigeria", "writers", "missing_reference")
    assert "prov:wasDerivedFrom" in query


def test_query_official_website_filter():
    query = build_query("nigeria", "musicians", "missing_official_website")
    assert "FILTER NOT EXISTS { ?item wdt:P856 ?officialWebsite. }" in query


def test_query_place_of_birth_filter():
    query = build_query("nigeria", "musicians", "missing_place_of_birth")
    assert "FILTER NOT EXISTS { ?item wdt:P19 ?placeOfBirth. }" in query
    assert 'BIND("missing_place_of_birth" AS ?taskType)' in query


def test_any_query_includes_place_of_birth_condition():
    query = build_query("nigeria", "writers", "any")
    assert '"missing_place_of_birth"' in query
    assert "NOT EXISTS { ?item wdt:P19 ?placeOfBirth. }" in query


def test_task_type_filters_include_place_of_birth():
    from services.sparql_builder import TASK_TYPE_FILTERS

    assert TASK_TYPE_FILTERS["missing_place_of_birth"] == (
        "FILTER NOT EXISTS { ?item wdt:P19 ?placeOfBirth. }"
    )


def test_query_africa_wide():
    query = build_query("africa", "writers", "missing_birthdate")
    assert "wdt:P27 ?ctry" in query
    assert "wdt:P30 wd:Q15" in query


def test_query_cached_region_uses_bounded_country_membership(temp_db):

    ensure_schema()
    conn = get_connection()
    for qid, name in (("Q148", "China"), ("Q17", "Japan")):
        conn.execute(
            "INSERT INTO countries (qid, name, iso2) VALUES (?, ?, ?)",
            (qid, name, None),
        )
        conn.execute(
            "INSERT INTO country_regions (country_qid, region_qid) VALUES (?, ?)",
            (qid, "Q48"),
        )
    conn.commit()
    conn.close()

    query = build_query("asia", "writers", "missing_birthdate")

    assert "VALUES ?ctry { wd:Q148 wd:Q17 }" in query
    assert "?item wdt:P27 ?ctry" in query
    assert "wdt:P30 wd:Q15" not in query


def test_query_uncached_region_raises(temp_db):

    with pytest.raises(ValueError, match="No cached country membership"):
        build_query("asia", "writers", "missing_birthdate")


@pytest.mark.parametrize("country,topic,task_type", [
    ("all", "writers", "missing_birthdate"),
    ("all", "all", "missing_birthdate"),
    ("nigeria", "all", "missing_description"),
    ("ghana", "writers", "any"),
    ("all", "all", "any"),
])
def test_query_supports_all_filter_options(country, topic, task_type):
    query = build_query(country, topic, task_type)

    assert "SELECT ?item ?topicName ?taskType" in query
    assert f"LIMIT {QUERY_LIMIT}" in query
    assert "SERVICE wikibase:label" not in query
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
              "scientists", "women_scientists", "footballers"]
    task_types = ["any"] + property_task_types()

    assert len(PROPERTIES) == 6
    for country in countries:
        for topic in topics:
            for task_type in task_types:
                if task_type != "any" and not property_applies_to_topic(
                        task_type, topic):
                    continue
                query = build_query(country, topic, task_type)
                assert "SELECT ?item" in query
                assert f"LIMIT {QUERY_LIMIT}" in query
                assert query.count("UNION") <= 6
                assert "SERVICE wikibase:label" not in query


def test_query_accepts_a_custom_limit_within_the_batch_cap():
    query = build_query("nigeria", "musicians", "missing_birthdate", limit=7)

    assert "LIMIT 7" in query
    assert "\nLIMIT 20\n" not in query


@pytest.mark.parametrize("limit", [0, -1, QUERY_LIMIT + 1, "many"])
def test_query_rejects_an_invalid_limit(limit):
    with pytest.raises(ValueError, match="limit must be"):
        build_query("nigeria", "musicians", "missing_birthdate", limit=limit)


def test_query_supports_a_background_offset_cursor():
    query = build_query(
        "nigeria", "musicians", "missing_birthdate",
        limit=QUERY_LIMIT, offset=40,
    )

    assert "OFFSET 40" in query
    assert "ORDER BY ?item" in query
    assert "OFFSET" not in build_query(
        "nigeria", "musicians", "missing_birthdate"
    )


def test_query_rejects_a_negative_offset():
    with pytest.raises(ValueError, match="offset must be"):
        build_query("nigeria", "musicians", "missing_birthdate", offset=-1)


def test_batch_cap_is_twenty():
    assert QUERY_LIMIT == 20
    assert MAX_QUERY_LIMIT == QUERY_LIMIT


def test_query_accepts_qid_directly():
    query = build_query("Q114", "musicians", "missing_birthdate")
    assert "wdt:P27 wd:Q114" in query


def test_query_women_scientists_topic():
    query = build_query("africa", "women_scientists", "missing_description")
    assert "wdt:P106 wd:Q901" in query
    assert "wdt:P21 wd:Q6581097" in query


def test_query_footballers_topic():
    query = build_query("nigeria", "footballers", "missing_birthdate")

    assert "wdt:P106 wd:Q937857" in query
    assert 'BIND("footballers" AS ?topicName)' in query


def test_large_topic_scan_is_bounded_but_batch_stays_twenty():
    query = build_query("all", "footballers", "missing_description")
    paged = build_query(
        "all", "footballers", "missing_description",
        limit=QUERY_LIMIT, offset=QUERY_LIMIT,
    )

    assert f"LIMIT {CANDIDATE_WINDOW}" in query
    assert "LIMIT 20" in query
    assert "hint:Prior hint:runFirst true" in query
    assert "OFFSET 2000" in paged
    assert "SERVICE wikibase:label" not in query


def test_unknown_topic_raises():
    with pytest.raises(ValueError, match="Unknown topic"):
        build_query("nigeria", "chefs", "missing_birthdate")


def test_unknown_task_type_raises():
    with pytest.raises(ValueError, match="Unknown task type"):
        build_query("nigeria", "musicians", "missing_shoe_size")


def test_property_must_apply_to_the_selected_topic():
    with pytest.raises(ValueError, match="does not apply"):
        build_query("nigeria", "writers", "missing_genre")


def test_unknown_country_raises():
    with pytest.raises(ValueError, match="Unknown country"):
        build_query("atlantis", "musicians", "missing_birthdate")
