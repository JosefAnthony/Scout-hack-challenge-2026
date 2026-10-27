import pytest

from services.sparql_builder import build_query


def test_query_contains_country_and_topic():
    query = build_query("nigeria", "musicians", "missing_birthdate")
    assert "wdt:P27 wd:Q1033" in query
    assert "wdt:P106 wd:Q639669" in query
    assert "MINUS { ?item wdt:P569 ?birthDate. }" in query
    assert "LIMIT 20" in query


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
