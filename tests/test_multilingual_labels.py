import logging

import pytest

from routes import tasks as tasks_routes
from services import i18n
from services import property_catalog as catalog
from services import validation_service as validation
from services.property_catalog import (
    LABEL_FALLBACK_LANGUAGE,
    LABEL_LANGUAGES,
    entity_languages,
    label_language_chain,
    normalize_label_language,
    resolve_label_language,
    validation_languages,
)
from utils.wikidata_api import WikidataApiError


@pytest.fixture(autouse=True)
def clean_memo():
    validation.clear_memo()
    yield
    validation.clear_memo()


def entity(**labels):
    return {
        "claims": {},
        "labels": {code: {"language": code, "value": value} for code, value in labels.items()},
    }


def task(qid="Q1", label=None, task_type="missing_birthdate"):
    data = {"qid": qid, "taskType": task_type}
    if label is not None:
        data["label"] = label
    return data


class FakeApi:
    """Records wbgetentities calls and serves canned entities."""

    def __init__(self, entities=None, error=None):
        self.entities = entities or {}
        self.error = error
        self.calls = []

    def __call__(self, qids, props="claims|descriptions|labels", languages="en"):
        self.calls.append({"qids": list(qids), "props": props, "languages": languages})
        if self.error:
            raise self.error
        return {qid: self.entities[qid] for qid in qids if qid in self.entities}


# ================= CONFIGURATION =================

@pytest.mark.parametrize("value, expected", [
    ("ha", "ha"),
    ("HA", "ha"),
    (" yo ", "yo"),
    ("pt-BR", "pt"),
    ("sw_KE", "sw"),
    ("xx", None),
    ("mul", None),
    ("", None),
    (None, None),
    ("en|fr", None),          # must never inject extra API languages
    ("../en", None),
    ("<script>", None),
])
def test_normalize_label_language(value, expected):
    assert normalize_label_language(value) == expected


def test_unsupported_language_resolves_to_the_default():
    assert resolve_label_language("xx") == catalog.DEFAULT_LABEL_LANGUAGE
    assert resolve_label_language(None) == catalog.DEFAULT_LABEL_LANGUAGE


@pytest.mark.parametrize("language, chain", [
    ("ha", ("ha", "mul", "en")),
    ("yo", ("yo", "mul", "en")),
    ("en", ("en", "mul")),
    ("xx", ("en", "mul")),
])
def test_label_language_chain_is_deterministic(language, chain):
    assert label_language_chain(language) == chain


def test_entity_languages_cover_labels_and_description_validation():
    assert "en" in validation_languages()
    assert entity_languages("ha") == ("ha", "mul", "en")
    assert entity_languages("en") == ("en", "mul")


def test_every_interface_language_is_a_label_language():
    for language in i18n.available_languages():
        assert language.code in LABEL_LANGUAGES


@pytest.mark.parametrize("codes, message", [
    (("fr", "ha"), "English fallback"),
    (("en", "en"), "duplicates"),
    (("en", "mul"), "fallback"),
    (("en", "EN!"), "Invalid"),
])
def test_label_language_configuration_is_validated(codes, message):
    with pytest.raises(ValueError, match=message):
        catalog._validate_label_languages(codes)


def test_server_default_comes_from_validated_environment(monkeypatch, caplog):
    monkeypatch.setenv(catalog.LABEL_LANGUAGE_ENV, "ha")
    assert catalog._configured_default() == "ha"

    monkeypatch.setenv(catalog.LABEL_LANGUAGE_ENV, "klingon")
    with caplog.at_level(logging.WARNING):
        assert catalog._configured_default() == LABEL_FALLBACK_LANGUAGE
    assert "not a configured label language" in caplog.text

    monkeypatch.delenv(catalog.LABEL_LANGUAGE_ENV)
    assert catalog._configured_default() == LABEL_FALLBACK_LANGUAGE


# ================= HYDRATION =================

def test_label_uses_the_selected_language(monkeypatch):
    api = FakeApi({"Q1": entity(ha="Najeriya", en="Nigeria")})
    monkeypatch.setattr(validation, "get_entities", api)

    open_tasks, _ = validation.filter_open_tasks([task()], language="ha")

    assert open_tasks[0]["label"] == "Najeriya"
    assert open_tasks[0]["labelLanguage"] == "ha"
    assert api.calls[0]["languages"] == "ha|mul|en"


@pytest.mark.parametrize("labels, expected", [
    ({"ha": "A", "mul": "B", "en": "C"}, ("A", "ha")),
    ({"mul": "B", "en": "C"}, ("B", "mul")),
    ({"en": "C"}, ("C", "en")),
    ({"fr": "D"}, ("Q1", None)),
    ({"ha": "   ", "en": "C"}, ("C", "en")),
])
def test_label_falls_back_in_a_fixed_order(monkeypatch, labels, expected):
    monkeypatch.setattr(validation, "get_entities", FakeApi({"Q1": entity(**labels)}))

    open_tasks, _ = validation.filter_open_tasks([task()], language="ha")

    assert (open_tasks[0]["label"], open_tasks[0]["labelLanguage"]) == expected


def test_english_request_prefers_english_over_mul(monkeypatch):
    monkeypatch.setattr(
        validation, "get_entities", FakeApi({"Q1": entity(mul="Marie Curie", en="Marie Curie (en)")})
    )
    open_tasks, _ = validation.filter_open_tasks([task()], language="en")
    assert open_tasks[0]["labelLanguage"] == "en"


def test_mul_only_items_no_longer_show_a_qid(monkeypatch):
    # e.g. Q7186 (Marie Curie) has a "mul" label and no English label.
    monkeypatch.setattr(validation, "get_entities", FakeApi({"Q7186": entity(mul="Marie Curie")}))
    open_tasks, _ = validation.filter_open_tasks([task("Q7186")], language="en")
    assert open_tasks[0]["label"] == "Marie Curie"


def test_stored_english_label_is_replaced_by_the_selected_language(monkeypatch):
    monkeypatch.setattr(validation, "get_entities", FakeApi({"Q1": entity(yo="Nàìjíríà", en="Nigeria")}))

    open_tasks, _ = validation.filter_open_tasks([task(label="Nigeria")], language="yo")

    assert open_tasks[0]["label"] == "Nàìjíríà"


def test_api_failure_keeps_stored_label_with_unknown_language(monkeypatch):
    monkeypatch.setattr(validation, "get_entities", FakeApi(error=WikidataApiError("down")))

    open_tasks, _ = validation.filter_open_tasks(
        [task("Q1", label="Nigeria"), task("Q2")], language="ha"
    )

    assert open_tasks[0]["label"] == "Nigeria"
    assert open_tasks[0]["labelLanguage"] is None
    assert open_tasks[1]["label"] == "Q2"
    assert open_tasks[1]["labelLanguage"] is None


def test_labels_are_memoized_per_language(monkeypatch):
    api = FakeApi({"Q1": entity(ha="Najeriya", en="Nigeria")})
    monkeypatch.setattr(validation, "get_entities", api)

    first, _ = validation.filter_open_tasks([task()], memoized=True, language="ha")
    again, _ = validation.filter_open_tasks([task()], memoized=True, language="ha")
    english, _ = validation.filter_open_tasks([task()], memoized=True, language="en")

    assert first[0]["label"] == again[0]["label"] == "Najeriya"
    assert english[0]["label"] == "Nigeria"
    assert len(api.calls) == 2  # Hausa once, English once


def test_unsupported_language_falls_back_to_default(monkeypatch):
    api = FakeApi({"Q1": entity(ha="Najeriya", en="Nigeria")})
    monkeypatch.setattr(validation, "get_entities", api)

    open_tasks, _ = validation.filter_open_tasks([task()], language="xx")

    assert open_tasks[0]["label"] == "Nigeria"
    assert api.calls[0]["languages"] == "en|mul"


def test_localize_labels_fetches_only_labels(monkeypatch):
    api = FakeApi({"Q1": entity(sw="Nigeria (sw)", en="Nigeria")})
    monkeypatch.setattr(validation, "get_entities", api)

    tasks = validation.localize_labels([task(label="Nigeria")], "sw")

    assert tasks[0]["label"] == "Nigeria (sw)"
    assert tasks[0]["labelLanguage"] == "sw"
    assert api.calls == [{"qids": ["Q1"], "props": "labels", "languages": "sw|mul|en"}]

    validation.localize_labels([task(label="Nigeria")], "sw")
    assert len(api.calls) == 1  # memoized


def test_localize_labels_keeps_stored_labels_when_the_api_fails(monkeypatch):
    monkeypatch.setattr(validation, "get_entities", FakeApi(error=WikidataApiError("down")))

    tasks = validation.localize_labels([task(label="Nigeria")], "sw")

    assert tasks[0]["label"] == "Nigeria"


# ================= API =================

SPARQL_ROWS = [{"item": {"value": "http://www.wikidata.org/entity/Q1"}}]
FINDER = "/api/tasks/?country=Q1033&topic=musicians&type=missing_birthdate"


@pytest.fixture
def client(temp_db, monkeypatch):
    import app as flask_app
    flask_app.app.config["TESTING"] = True
    monkeypatch.setattr(tasks_routes, "run_query", lambda query: SPARQL_ROWS)
    monkeypatch.setattr(
        validation, "get_entities", FakeApi({"Q1": entity(ig="Naịjirịa", en="Nigeria")})
    )
    with flask_app.app.test_client() as c:
        yield c


def test_api_returns_labels_in_the_selected_language(client):
    body = client.get(FINDER + "&lang=ig").get_json()

    assert body["labelLanguage"] == "ig"
    assert body["tasks"][0]["label"] == "Naịjirịa"
    assert body["tasks"][0]["labelLanguage"] == "ig"


def test_api_falls_back_to_english_for_unsupported_language(client):
    body = client.get(FINDER + "&lang=zz").get_json()

    assert body["labelLanguage"] == "en"
    assert body["tasks"][0]["label"] == "Nigeria"


def test_api_defaults_to_the_configured_language(client):
    body = client.get(FINDER).get_json()
    assert body["labelLanguage"] == catalog.DEFAULT_LABEL_LANGUAGE


def test_api_reports_fallback_language_per_task(client, monkeypatch):
    monkeypatch.setattr(validation, "get_entities", FakeApi({"Q1": entity(en="Nigeria")}))
    body = client.get(FINDER + "&lang=yo").get_json()

    assert body["labelLanguage"] == "yo"
    assert body["tasks"][0]["labelLanguage"] == "en"


def test_campaign_tasks_use_the_selected_language(client, monkeypatch):
    from tests.test_api import make_task, seed_pool

    seed_pool([make_task(qid="Q1", label="Nigeria")],
              topic="musicians", task_type="missing_birthdate")
    seed_pool([make_task(qid="Q1", label="Nigeria", task_type="missing_genre")],
              topic="musicians", task_type="missing_genre")

    body = client.get("/api/tasks/campaign/nigerian_musicians?lang=ig").get_json()

    assert body["tasks"] and all(t["label"] == "Naịjirịa" for t in body["tasks"])
    assert all(t["labelLanguage"] == "ig" for t in body["tasks"])


# ================= DISCOVERY =================

def test_discovery_stores_labels_in_the_english_fallback(monkeypatch):
    import discover_tasks

    seen = {}

    def fake_filter(tasks, **kwargs):
        seen.update(kwargs)
        return list(tasks), []

    monkeypatch.setattr(discover_tasks, "filter_open_tasks", fake_filter)
    monkeypatch.setattr(discover_tasks, "run_query", lambda query: SPARQL_ROWS)

    from tests.test_discover_tasks import seed_combo
    key = "Nigeria|musicians|missing_birthdate|"
    seed_combo(key)
    discover_tasks.refresh_combo(key)

    assert seen.get("language") == LABEL_FALLBACK_LANGUAGE


# ================= PAGES =================

def test_pages_load_the_label_helper_with_a_translated_tooltip(client):
    client.set_cookie(i18n.COOKIE_NAME, "ha")
    for path in ("/", "/campaigns"):
        body = client.get(path).get_data(as_text=True)
        assert 'src="/static/task-labels.js' in body
        assert 'data-fallback-title="Babu lakabi a harshenku tukuna"' in body
