from dataclasses import replace

import pytest

from discover_tasks import concrete_pairs, expand_request_key
from routes import tasks as tasks_routes
from services import property_catalog as catalog
from services.cache_service import (
    count_pool_tasks,
    get_combo_state,
    get_task_ids,
    link_combo_tasks,
    make_search_key,
    save_tasks,
)
from services.campaigns import get_campaigns
from services.sparql_builder import TASK_TYPE_FILTERS, build_query
from utils import fetcher


def make_task(qid, task_type, topic="musicians", country="Nigeria"):
    return {
        "qid": qid,
        "label": f"Test {qid}",
        "country": country,
        "topic": topic,
        "taskType": task_type,
        "message": "Missing data",
        "action": "Add a sourced value",
        "property": "Test property",
        "wikidataUrl": f"http://www.wikidata.org/entity/{qid}",
        "difficulty": "beginner",
        "hint": "Use a reliable source.",
        "fetchedAt": None,
    }


def seed_broad_pool(tasks, country="Nigeria", topic="musicians"):
    save_tasks(tasks)
    key = make_search_key(country, topic, "any")
    link_combo_tasks(key, get_task_ids(tasks))
    return key


def claim_property(key, label, property_id, topics):
    """Build a valid future catalog entry from an existing ready definition."""
    return replace(
        catalog.PROPERTIES["missing_birthdate"],
        key=key,
        label=label,
        description=f"{label} on the item.",
        display_label=f"{label} ({property_id})",
        message=f"Missing {label.lower()}",
        action=f"Add {label.lower()}",
        entity_types=("person",),
        topics=topics,
        sort_order=60,
        generation=catalog.GenerationRule(
            kind=catalog.RULE_MISSING_CLAIM,
            property_id=property_id,
            value_variable=key,
        ),
    )


@pytest.fixture
def client(temp_db, monkeypatch):
    import app as flask_app

    flask_app.app.config["TESTING"] = True
    monkeypatch.setattr(
        tasks_routes,
        "filter_open_tasks",
        lambda tasks, memoized=False: (list(tasks), []),
    )
    with flask_app.app.test_client() as test_client:
        yield test_client


@pytest.fixture
def editable_catalog(monkeypatch):
    """Isolate catalog registrations added by a single test."""
    monkeypatch.setattr(catalog, "PROPERTIES", dict(catalog.PROPERTIES))
    return catalog.PROPERTIES


def test_implemented_gate_derives_every_catalog_view():
    ready = {
        prop.key for prop in catalog.PROPERTIES.values()
        if prop.generation.is_implemented()
    }

    assert set(catalog.property_task_types()) == ready
    assert set(catalog.task_labels()) == ready
    assert set(catalog.property_applicability_map()) == ready
    assert set(dict(catalog.property_options())) - {"any"} == ready
    assert set(TASK_TYPE_FILTERS) == ready
    assert all(catalog.is_property_implemented(key) for key in ready)


def test_any_expands_to_every_applicable_implemented_task_type():
    expected = {
        (topic.key, prop.key)
        for topic in catalog.TOPICS.values()
        for prop in catalog.implemented_properties()
        if catalog.property_applies_to_topic(prop.key, topic.key)
    }

    pairs = concrete_pairs("all", "any")

    assert set(pairs) == expected
    assert len(pairs) == len(expected)  # no duplicate combos


def test_nigeria_musicians_any_returns_all_applicable_musician_types(
        client, monkeypatch):
    expected = {
        prop.key for prop in catalog.implemented_properties()
        if catalog.property_applies_to_topic(prop.key, "musicians")
    }
    tasks = [
        make_task(f"Q{i}", task_type)
        for i, task_type in enumerate(sorted(expected), start=1)
    ]
    seed_broad_pool(tasks)

    def no_wdqs(query):
        raise AssertionError("broad page loads must not query WDQS")

    monkeypatch.setattr(fetcher, "run_query", no_wdqs)
    response = client.get(
        "/api/tasks/?country=nigeria&topic=musicians&type=any&meta=1"
    )
    body = response.get_json()

    assert response.status_code == 200
    assert {task["taskType"] for task in body["tasks"]} == expected
    assert "missing_genre" in expected
    assert body["total"] == len(expected)


def test_nigeria_writers_any_excludes_properties_outside_the_topic(
        client, temp_db, monkeypatch):
    expected = {
        prop.key for prop in catalog.implemented_properties()
        if catalog.property_applies_to_topic(prop.key, "writers")
    }

    assert "missing_genre" not in expected
    assert all(
        task_type != "missing_genre"
        for _, task_type in concrete_pairs("writers", "any")
    )

    keys = expand_request_key("Nigeria|writers|any|")
    assert all("missing_genre" not in key for key in keys)
    assert get_combo_state(
        make_search_key("Nigeria", "writers", "missing_genre")
    ) is None

    seed_broad_pool(
        [make_task(f"Q{i}", task_type, topic="writers")
         for i, task_type in enumerate(sorted(expected), start=1)],
        topic="writers",
    )

    def no_wdqs(query):
        raise AssertionError("writer page loads must not query WDQS")

    monkeypatch.setattr(fetcher, "run_query", no_wdqs)
    body = client.get(
        "/api/tasks/?country=nigeria&topic=writers&type=any&meta=1"
    ).get_json()

    assert {task["taskType"] for task in body["tasks"]} == expected
    assert all(task["taskType"] != "missing_genre" for task in body["tasks"])


def test_selecting_one_property_returns_only_that_property(client, monkeypatch):
    tasks = [
        make_task("Q1", "missing_genre"),
        make_task("Q2", "missing_birthdate"),
    ]
    seed_broad_pool(tasks)
    save_tasks(tasks)
    link_combo_tasks(
        make_search_key("Nigeria", "musicians", "missing_genre"),
        get_task_ids([tasks[0]]),
    )

    def no_wdqs(query):
        raise AssertionError("specific property pages must not query WDQS")

    monkeypatch.setattr(fetcher, "run_query", no_wdqs)
    body = client.get(
        "/api/tasks/?country=nigeria&topic=musicians&type=missing_genre"
    ).get_json()

    assert [task["qid"] for task in body["tasks"]] == ["Q1"]
    assert {task["taskType"] for task in body["tasks"]} == {"missing_genre"}


def test_new_implemented_property_is_automatically_included(
        editable_catalog, client):
    editable_catalog["missing_award"] = claim_property(
        "missing_award", "Award", "P166", ("musicians",)
    )

    assert "missing_award" in catalog.property_task_types()
    assert dict(catalog.property_options())["missing_award"] == "Award"
    assert catalog.task_labels()["missing_award"] == "Award"
    assert catalog.property_applicability_map()["missing_award"] == ["musicians"]

    assert ("musicians", "missing_award") in concrete_pairs("musicians", "any")
    assert ("writers", "missing_award") not in concrete_pairs("writers", "any")

    any_query = build_query("nigeria", "musicians", "any")
    assert '"missing_award"' in any_query
    assert "P166" in any_query
    assert "P166" in build_query("nigeria", "musicians", "missing_award")
    assert catalog.validate_selection("musicians", "missing_award") is None

    html = client.get("/").get_data(as_text=True)
    assert '<option value="missing_award">Award</option>' in html


def test_entity_type_applicability_hides_a_property_from_every_topic(
        editable_catalog):
    editable_catalog["missing_org"] = replace(
        claim_property("missing_org", "Organisation", "P159", None),
        entity_types=("organization",),
    )

    assert catalog.is_property_implemented("missing_org") is True
    assert catalog.property_applicability_map()["missing_org"] == []
    assert catalog.property_applies_to_topic("missing_org", "all") is False
    assert all(
        task_type != "missing_org"
        for _, task_type in concrete_pairs("all", "any")
    )


def test_unimplemented_properties_are_excluded_everywhere(
        editable_catalog, client):
    editable_catalog["missing_planned"] = replace(
        catalog.PROPERTIES["missing_birthdate"],
        key="missing_planned",
        label="Planned property",
        generation=catalog.GenerationRule(
            kind="planned_rule", property_id="P999"
        ),
    )
    editable_catalog["missing_incomplete"] = replace(
        catalog.PROPERTIES["missing_birthdate"],
        key="missing_incomplete",
        label="Incomplete property",
        generation=catalog.GenerationRule(kind=catalog.RULE_MISSING_CLAIM),
    )

    for key in ("missing_planned", "missing_incomplete"):
        assert key not in catalog.property_task_types()
        assert key not in dict(catalog.property_options())
        assert key not in catalog.task_labels()
        assert key not in catalog.property_applicability_map()
        assert catalog.is_property_implemented(key) is False
        assert catalog.property_applies_to_topic(key, "musicians") is False
        assert all(task_type != key for _, task_type in concrete_pairs(
            "musicians", "any"))
        assert f'"{key}"' not in build_query("nigeria", "musicians", "any")

        with pytest.raises(ValueError, match="not implemented"):
            catalog.validate_selection("musicians", key)
        with pytest.raises(ValueError, match="not implemented"):
            catalog.gap_sparql(key)
        with pytest.raises(ValueError, match="not implemented"):
            build_query("nigeria", "musicians", key)

        response = client.get(
            "/api/tasks/?country=nigeria&topic=musicians"
            f"&type={key}"
        )
        assert response.status_code == 400
        assert "not implemented" in response.get_json()["error"]


def test_any_pool_deduplicates_by_qid_and_task_type(client, monkeypatch):
    first = make_task("Q100", "missing_genre")
    second = make_task("Q100", "missing_birthdate")
    key = seed_broad_pool([first, first, second])

    def no_wdqs(query):
        raise AssertionError("pool reads must not query WDQS")

    monkeypatch.setattr(fetcher, "run_query", no_wdqs)
    body = client.get(
        "/api/tasks/?country=nigeria&topic=musicians&type=any&meta=1"
    ).get_json()

    assert count_pool_tasks(key) == 2
    assert body["total"] == 2
    assert [task["qid"] for task in body["tasks"]] == ["Q100", "Q100"]
    assert {task["taskType"] for task in body["tasks"]} == {
        "missing_genre", "missing_birthdate"
    }


def test_existing_campaigns_and_stable_task_ids_continue_working():
    expected = {
        "nigerian_musicians": ["missing_genre", "missing_birthdate"],
        "african_writers": ["missing_birthdate", "missing_description"],
        "politicians_cleanup": ["missing_description", "missing_reference"],
        "women_in_science": [
            "missing_birthdate", "missing_description", "missing_reference"
        ],
    }

    campaigns = {campaign["id"]: campaign for campaign in get_campaigns()}

    assert set(campaigns) == set(expected)
    for campaign_id, task_types in expected.items():
        campaign = campaigns[campaign_id]
        assert campaign["task_types"] == task_types
        for task_type in task_types:
            assert task_type in catalog.property_task_types()
            assert catalog.property_applies_to_topic(
                task_type, campaign["topic"]
            )
