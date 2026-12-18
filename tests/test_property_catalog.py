from dataclasses import replace

import pytest

from services import property_catalog
from services.campaigns import get_campaigns
from services.property_catalog import (
    CATALOG_VERSION,
    CATEGORY_CLAIM,
    CATEGORY_DESCRIPTION,
    CATEGORY_REFERENCE,
    ENTITY_TYPES,
    PROPERTIES,
    TOPICS,
    gap_sparql,
    is_gap_open,
    property_applies_to_topic,
    property_applicability_map,
    property_options,
    property_task_types,
    task_labels,
    topic_metadata,
    topic_options,
    validate_selection,
)
from services.task_types import (
    TASK_DEFINITIONS,
    build_tasks,
    get_difficulty,
    get_hint,
    get_language,
)


def test_query_limit_defaults_to_the_documented_batch_size():
    assert property_catalog.DEFAULT_QUERY_LIMIT == 20
    assert property_catalog.MAX_QUERY_LIMIT == 20
    assert 1 <= property_catalog.QUERY_LIMIT <= property_catalog.MAX_QUERY_LIMIT


def test_configured_query_limit_reads_a_safe_environment_value(monkeypatch):
    monkeypatch.setenv(property_catalog.QUERY_LIMIT_ENV, "7")

    assert property_catalog._configured_query_limit() == 7


@pytest.mark.parametrize("raw", ["", "0", "-3", "21", "many"])
def test_configured_query_limit_rejects_invalid_values(monkeypatch, raw):
    monkeypatch.setenv(property_catalog.QUERY_LIMIT_ENV, raw)

    assert (
        property_catalog._configured_query_limit()
        == property_catalog.DEFAULT_QUERY_LIMIT
    )


def test_catalog_has_a_version_and_stable_task_ids():
    assert CATALOG_VERSION == 1
    assert property_task_types() == [
        "missing_birthdate",
        "missing_genre",
        "missing_description",
        "missing_reference",
        "missing_official_website",
        "missing_place_of_birth",
        "missing_place_of_death",
    ]


def test_every_property_has_the_required_configuration():
    for prop in PROPERTIES.values():
        assert prop.label
        assert prop.description
        assert prop.category
        assert prop.difficulty
        assert prop.entity_types
        assert prop.generation.kind
        assert prop.sort_order > 0


def test_description_language_metadata_comes_from_generation_rule(monkeypatch):
    from services import property_catalog as catalog

    assert catalog.PROPERTIES["missing_description"].generation.language is None
    assert get_language("missing_description") == "en"
    assert get_language("missing_birthdate") is None

    data = [{"item": {"value": "http://www.wikidata.org/entity/Q1"}}]
    for language_code in ("fr", "es", "zh-hans"):
        localized_definition = replace(
            catalog.PROPERTIES["missing_description"],
            generation=replace(
                catalog.PROPERTIES["missing_description"].generation,
                language=language_code,
            ),
        )
        monkeypatch.setitem(
            catalog.PROPERTIES,
            "missing_description",
            localized_definition,
        )
        tasks = build_tasks(data, "Nigeria", "writers", "missing_description")
        assert get_language("missing_description") == language_code
        assert tasks[0]["language"] == language_code

    birthdate_tasks = build_tasks(
        data, "Nigeria", "musicians", "missing_birthdate"
    )
    assert birthdate_tasks[0]["language"] is None


def test_property_ids_and_categories_are_explicit():
    assert PROPERTIES["missing_birthdate"].property_id == "P569"
    assert PROPERTIES["missing_genre"].property_id == "P136"
    assert PROPERTIES["missing_description"].property_id == "schema:description"
    assert PROPERTIES["missing_reference"].property_id == "P27"
    assert PROPERTIES["missing_official_website"].property_id == "P856"
    assert PROPERTIES["missing_place_of_birth"].property_id == "P19"

    assert PROPERTIES["missing_place_of_birth"].category == CATEGORY_CLAIM
    assert PROPERTIES["missing_description"].category == CATEGORY_DESCRIPTION
    assert PROPERTIES["missing_reference"].category == CATEGORY_REFERENCE


def test_applicability_is_derived_from_topics_and_entity_types():
    assert property_applies_to_topic("missing_genre", "musicians") is True
    assert property_applies_to_topic("missing_genre", "writers") is False
    assert property_applies_to_topic("missing_genre", "all") is True
    assert property_applies_to_topic("missing_birthdate", "footballers") is True

    assert property_applicability_map()["missing_genre"] == ["musicians"]
    assert property_applicability_map()["missing_birthdate"] == ["*"]
    assert property_applicability_map()["missing_place_of_birth"] == ["*"]
    assert property_applies_to_topic("missing_place_of_birth", "writers") is True
    assert property_applies_to_topic("missing_place_of_birth", "all") is True


def test_validate_selection_rejects_an_irrelevant_property():
    validate_selection("musicians", "missing_genre")
    validate_selection("all", "missing_genre")

    try:
        validate_selection("writers", "missing_genre")
    except ValueError as error:
        assert "does not apply" in str(error)
    else:
        raise AssertionError("genre should not apply to writers")


def test_topic_metadata_exposes_catalog_descriptions_and_entity_types():
    metadata = {topic["key"]: topic for topic in topic_metadata()}

    assert set(metadata) == set(TOPICS)
    for key, definition in TOPICS.items():
        assert metadata[key] == {
            "key": key,
            "label": definition.label,
            "description": definition.description,
            "entity_types": [
                {
                    "key": entity_type,
                    "label": ENTITY_TYPES[entity_type]["label"],
                }
                for entity_type in definition.entity_types
            ],
        }


def test_validate_selection_rejects_an_unsupported_topic():
    try:
        validate_selection("chefs", "any")
    except ValueError as error:
        assert "Unknown topic" in str(error)
    else:
        raise AssertionError("unsupported topics must be rejected")


def test_gap_sparql_is_generated_from_rules():
    assert gap_sparql("missing_birthdate") == (
        "FILTER NOT EXISTS { ?item wdt:P569 ?birthDate. }"
    )
    assert gap_sparql("missing_genre") == (
        "FILTER NOT EXISTS { ?item wdt:P136 ?genre. }"
    )
    assert 'FILTER(LANG(?itemDescription) = "en")' in gap_sparql(
        "missing_description"
    )
    assert "prov:wasDerivedFrom" in gap_sparql("missing_reference")
    assert gap_sparql("missing_official_website") == (
        "FILTER NOT EXISTS { ?item wdt:P856 ?officialWebsite. }"
    )
    assert gap_sparql("missing_place_of_birth") == (
        "FILTER NOT EXISTS { ?item wdt:P19 ?placeOfBirth. }"
    )


def test_any_mode_conditions_are_boolean_expressions():
    for key in ("missing_birthdate", "missing_genre", "missing_description",
                "missing_official_website", "missing_place_of_birth"):
        condition = PROPERTIES[key].generation.sparql_condition()
        assert condition.startswith("NOT EXISTS")
        assert not condition.startswith("FILTER")

    assert PROPERTIES["missing_reference"].generation.sparql_condition().startswith(
        "EXISTS"
    )


def test_validation_uses_the_same_rules():
    entity = {
        "claims": {
            "P27": [{"references": []}],
        },
        "descriptions": {"en": {"value": "A person"}},
    }

    assert is_gap_open("missing_birthdate", entity) is True
    assert is_gap_open("missing_description", entity) is False
    assert is_gap_open("missing_reference", entity) is True
    assert is_gap_open("missing_official_website", entity) is True
    assert is_gap_open("missing_place_of_birth", entity) is True
    assert is_gap_open(
        "missing_place_of_birth",
        {"claims": {"P19": [{}]}},
    ) is False
    assert is_gap_open("unknown_task", entity) is True


def test_ui_options_come_from_the_catalog():
    topic_values = dict(topic_options())
    property_values = dict(property_options())

    assert topic_values["all"] == "All topics"
    assert topic_values["footballers"] == "Footballers"
    assert property_values["any"] == "Any missing property"
    assert property_values["missing_reference"] == "References"
    assert property_values["missing_official_website"] == "Official website"
    assert property_values["missing_place_of_birth"] == "Place of birth"
    assert task_labels()["missing_genre"] == "Genre"


def test_task_copy_and_difficulty_come_from_the_catalog():
    assert TASK_DEFINITIONS["missing_birthdate"]["property"] == "Date of Birth (P569)"
    assert TASK_DEFINITIONS["missing_official_website"]["property"] == (
        "Official website (P856)"
    )
    assert TASK_DEFINITIONS["missing_place_of_birth"]["property"] == (
        "Place of birth (P19)"
    )
    assert TASK_DEFINITIONS["missing_place_of_birth"]["message"] == (
        "Missing place of birth"
    )
    assert get_difficulty("missing_genre") == "intermediate"
    assert get_difficulty("missing_place_of_birth") == "beginner"
    assert "streaming service" in get_hint("missing_genre")
    assert "Wikipedia" in get_hint("missing_place_of_birth")


def test_campaigns_still_use_valid_task_ids():
    campaigns = get_campaigns()

    assert {campaign["id"] for campaign in campaigns} == {
        "nigerian_musicians",
        "african_writers",
        "politicians_cleanup",
        "women_in_science",
    }
    for campaign in campaigns:
        for task_type in campaign["task_types"]:
            assert property_applies_to_topic(task_type, campaign["topic"])
