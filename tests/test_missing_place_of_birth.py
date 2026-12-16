from dataclasses import replace

import pytest

from discover_tasks import concrete_pairs
from routes import tasks as tasks_routes
from services import property_catalog as catalog
from services.sparql_builder import build_query


def place_of_birth_task():
    return {
        "qid": "Q42",
        "label": "Example Person",
        "country": "Nigeria",
        "topic": "musicians",
        "taskType": "missing_place_of_birth",
        "message": "Missing place of birth",
        "action": "Find and add the person's place of birth from a reliable source",
        "property": "Place of birth (P19)",
        "wikidataUrl": "http://www.wikidata.org/entity/Q42",
        "difficulty": "beginner",
        "hint": "Use a reliable source.",
        "fetchedAt": None,
    }


@pytest.fixture
def client(temp_db, monkeypatch):
    import app as flask_app

    flask_app.app.config["TESTING"] = True
    def fake_filter(tasks, *args, **kwargs):
        if kwargs.get("return_metadata"):
            return list(tasks), [], {
                "labelHydrationFallback": False,
                "gapValidationFallback": False,
            }
        return list(tasks), []

    monkeypatch.setattr(tasks_routes, "filter_open_tasks", fake_filter)
    with flask_app.app.test_client() as test_client:
        yield test_client


def test_place_of_birth_catalog_entry_is_configured_and_applicable():
    prop = catalog.PROPERTIES["missing_place_of_birth"]

    assert prop.property_id == "P19"
    assert prop.label == "Place of birth"
    assert prop.display_label == "Place of birth (P19)"
    assert prop.category == catalog.CATEGORY_CLAIM
    assert prop.difficulty == "beginner"
    assert prop.entity_types == ("person",)
    assert prop.topics is None
    assert prop.generation.kind == catalog.RULE_MISSING_CLAIM
    assert prop.generation.property_id == "P19"
    assert prop.generation.is_implemented() is True

    assert "missing_place_of_birth" in catalog.property_task_types()
    assert dict(catalog.property_options())["missing_place_of_birth"] == (
        "Place of birth"
    )
    assert catalog.property_applicability_map()["missing_place_of_birth"] == ["*"]
    for topic in catalog.TOPICS:
        assert catalog.property_applies_to_topic(
            "missing_place_of_birth", topic
        )

    pairs = concrete_pairs("all", "any")
    assert all(
        (topic, "missing_place_of_birth") in pairs
        for topic in catalog.TOPICS
    )
    assert catalog.campaign_task_types_are_valid([
        {"topic": "writers", "task_types": ["missing_place_of_birth"]},
    ])


def test_place_of_birth_builds_specific_and_any_wdqs_queries():
    specific = build_query("nigeria", "writers", "missing_place_of_birth")

    assert "FILTER NOT EXISTS { ?item wdt:P19 ?placeOfBirth. }" in specific
    assert 'BIND("missing_place_of_birth" AS ?taskType)' in specific

    any_query = build_query("nigeria", "all", "any")

    assert '"missing_place_of_birth"' in any_query
    assert "NOT EXISTS { ?item wdt:P19 ?placeOfBirth. }" in any_query


def test_place_of_birth_works_for_specific_and_any_api_searches(
    client, monkeypatch
):
    calls = []

    def fake_search(resolved, topic, task_type, limit, **kwargs):
        calls.append((resolved["name"], topic, task_type, limit))
        return [place_of_birth_task()]

    monkeypatch.setattr(tasks_routes, "search_tasks", fake_search)

    specific = client.get(
        "/api/tasks/?country=nigeria&topic=musicians"
        "&type=missing_place_of_birth"
    )
    assert specific.status_code == 200
    assert [
        task["taskType"] for task in specific.get_json()["tasks"]
    ] == ["missing_place_of_birth"]

    any_response = client.get(
        "/api/tasks/?country=nigeria&topic=musicians&type=any"
    )
    assert any_response.status_code == 200
    assert [
        task["taskType"] for task in any_response.get_json()["tasks"]
    ] == ["missing_place_of_birth"]

    assert calls == [
        ("Nigeria", "musicians", "missing_place_of_birth", 20),
        ("Nigeria", "musicians", "any", 20),
    ]


@pytest.mark.parametrize(
    "generation",
    [
        catalog.GenerationRule(kind=catalog.RULE_MISSING_CLAIM),
        catalog.GenerationRule(kind="planned_rule", property_id="P19"),
    ],
)
def test_place_of_birth_appears_only_when_generation_rule_is_implemented(
    client, monkeypatch, generation
):
    key = "missing_place_of_birth"
    monkeypatch.setattr(catalog, "PROPERTIES", dict(catalog.PROPERTIES))
    catalog.PROPERTIES[key] = replace(
        catalog.PROPERTIES[key],
        generation=generation,
    )

    assert catalog.is_property_implemented(key) is False
    assert key not in catalog.property_task_types()
    assert key not in dict(catalog.property_options())
    assert key not in catalog.task_labels()
    assert key not in catalog.property_applicability_map()
    assert catalog.property_applies_to_topic(key, "writers") is False
    assert all(
        task_type != key for _, task_type in concrete_pairs("all", "any")
    )
    assert f'"{key}"' not in build_query("nigeria", "musicians", "any")

    with pytest.raises(ValueError, match="not implemented"):
        catalog.validate_selection("musicians", key)
    with pytest.raises(ValueError, match="not implemented"):
        catalog.gap_sparql(key)
    with pytest.raises(ValueError, match="not implemented"):
        build_query("nigeria", "musicians", key)

    response = client.get(
        f"/api/tasks/?country=nigeria&topic=musicians&type={key}"
    )
    assert response.status_code == 400
    assert "not implemented" in response.get_json()["error"]

    homepage = client.get("/").get_data(as_text=True)
    assert f'<option value="{key}"' not in homepage


def test_place_of_birth_task_detail_renders_catalog_copy(client):
    response = client.get(
        "/tasks/Q42/missing_place_of_birth?topic=writers"
    )

    assert response.status_code == 200
    assert b"Place of birth (P19)" in response.data
    assert b"Missing place of birth" in response.data
    assert b"place of birth from a reliable source" in response.data
    assert b"Wikipedia article" in response.data
