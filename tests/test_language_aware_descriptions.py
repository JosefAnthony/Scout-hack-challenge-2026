"""The description gap follows the selected language (T448504).

WDQS (the SPARQL gap filter) and wbgetentities (validation) must always look at
the same description language, chosen per request with ``?lang=``.
"""

import re
from dataclasses import replace

import pytest

from routes import tasks as tasks_routes
from services import property_catalog as catalog
from services import validation_service as validation
from services.property_catalog import (
    LABEL_LANGUAGES,
    POOL_LANGUAGE,
    RULE_MISSING_DESCRIPTION,
    GenerationRule,
    gap_language,
    gap_sparql,
    is_gap_open,
    validation_languages,
)
from services.sparql_builder import build_query
from services.task_types import build_tasks
from utils.fetcher import FetchError

DESCRIPTION = "missing_description"
LANG_FILTER = re.compile(r'LANG\(\?itemDescription\) = "([^"]*)"')


@pytest.fixture(autouse=True)
def clean_memo():
    validation.clear_memo()
    yield
    validation.clear_memo()


def entity(descriptions=None, labels=None):
    return {
        "claims": {},
        "labels": {
            code: {"language": code, "value": value}
            for code, value in (labels or {"en": "Test Person"}).items()
        },
        "descriptions": {
            code: {"language": code, "value": value}
            for code, value in (descriptions or {}).items()
        },
    }


def task(qid="Q1", task_type=DESCRIPTION):
    return {"qid": qid, "taskType": task_type, "label": qid}


class FakeApi:
    """Records wbgetentities calls and serves canned entities."""

    def __init__(self, entities=None):
        self.entities = entities or {}
        self.calls = []

    def __call__(self, qids, props="claims|descriptions|labels", languages="en"):
        self.calls.append({"qids": list(qids), "languages": languages.split("|")})
        return {qid: self.entities[qid] for qid in qids if qid in self.entities}


def query_languages(query):
    return set(LANG_FILTER.findall(query))


# ================= RULE =================

def test_description_rule_has_no_hardcoded_language():
    rule = catalog.PROPERTIES[DESCRIPTION].generation
    assert rule.language is None
    assert rule.is_implemented()


@pytest.mark.parametrize("requested, expected", [
    ("yo", "yo"),
    ("HA", "ha"),
    ("pt-BR", "pt"),
    (None, catalog.DEFAULT_LABEL_LANGUAGE),
    ("zz", catalog.DEFAULT_LABEL_LANGUAGE),
    ('en") } #', catalog.DEFAULT_LABEL_LANGUAGE),
    ("en|fr", catalog.DEFAULT_LABEL_LANGUAGE),
])
def test_gap_language_is_validated(requested, expected):
    assert gap_language(DESCRIPTION, requested) == expected
    assert query_languages(gap_sparql(DESCRIPTION, requested)) == {expected}


def test_language_independent_gaps_have_no_gap_language():
    assert gap_language("missing_birthdate", "yo") is None
    assert gap_language("missing_reference", "yo") is None
    assert gap_language("unknown_task", "yo") is None


def test_a_pinned_rule_language_wins_over_the_request():
    rule = GenerationRule(kind=RULE_MISSING_DESCRIPTION, language="fr")
    assert rule.gap_language("yo") == "fr"
    assert query_languages(rule.sparql_condition("yo")) == {"fr"}


def test_a_pinned_language_is_never_written_into_sparql_unchecked():
    rule = GenerationRule(kind=RULE_MISSING_DESCRIPTION, language='en") }')
    assert not rule.is_implemented()
    with pytest.raises(ValueError):
        rule.sparql_gap()


def test_pinned_languages_must_be_configured(monkeypatch):
    prop = catalog.PROPERTIES[DESCRIPTION]
    bad = replace(prop, generation=GenerationRule(RULE_MISSING_DESCRIPTION, language="xx"))
    monkeypatch.setitem(catalog.PROPERTIES, DESCRIPTION, bad)
    with pytest.raises(ValueError, match="not in LABEL_LANGUAGES"):
        catalog._validate_rule_languages()


# ================= MISSING / FOUND =================

def test_missing_description_in_the_selected_language_is_open():
    found_in_english_only = entity({"en": "Nigerian musician"})
    assert is_gap_open(DESCRIPTION, found_in_english_only, "yo") is True
    assert is_gap_open(DESCRIPTION, found_in_english_only, "en") is False


def test_found_description_in_the_selected_language_is_closed():
    found = entity({"yo": "Ol├│rin ß╗ìmß╗ì N├á├¼j├¡r├¡├á"})
    assert is_gap_open(DESCRIPTION, found, "yo") is False
    assert is_gap_open(DESCRIPTION, found, "en") is True


def test_blank_description_counts_as_missing():
    assert is_gap_open(DESCRIPTION, entity({"ha": "  "}), "ha") is True


def test_default_language_is_used_without_a_request_language():
    assert is_gap_open(DESCRIPTION, entity({"en": "Singer"})) is False
    assert is_gap_open(DESCRIPTION, entity({"fr": "Chanteur"})) is True


# ================= SPARQL AND VALIDATION AGREE =================

@pytest.mark.parametrize("language", LABEL_LANGUAGES)
@pytest.mark.parametrize("topic, task_type", [
    ("musicians", DESCRIPTION),
    ("all", DESCRIPTION),
    ("musicians", "any"),
    ("all", "any"),
])
def test_sparql_and_wbgetentities_use_the_same_language(
    monkeypatch, language, topic, task_type
):
    query = build_query("Q1033", topic, task_type, language=language)
    assert query_languages(query) == {language}

    other = "fr" if language != "fr" else "en"
    api = FakeApi({
        "Q1": entity({language: "described"}),   # found -> closed
        "Q2": entity({other: "described"}),      # missing -> open
    })
    monkeypatch.setattr(validation, "get_entities", api)

    open_tasks, _ = validation.filter_open_tasks(
        [task("Q1"), task("Q2")], language=language
    )

    assert language in api.calls[0]["languages"]
    assert [t["qid"] for t in open_tasks] == ["Q2"]
    assert open_tasks[0]["gapLanguage"] == language


def test_unsupported_language_falls_back_identically_in_both_places(monkeypatch):
    api = FakeApi({"Q1": entity({"en": "Singer"})})
    monkeypatch.setattr(validation, "get_entities", api)

    query = build_query("Q1033", "musicians", DESCRIPTION, language="zz")
    open_tasks, _ = validation.filter_open_tasks([task()], language="zz")

    assert query_languages(query) == {catalog.DEFAULT_LABEL_LANGUAGE}
    assert catalog.DEFAULT_LABEL_LANGUAGE in api.calls[0]["languages"]
    assert open_tasks == []


def test_validation_languages_follow_the_request():
    assert validation_languages("sw") == ("sw",)
    assert validation_languages() == (catalog.DEFAULT_LABEL_LANGUAGE,)


def test_other_gaps_are_unaffected_by_the_language():
    with_birthdate = {"claims": {"P569": [{}]}, "descriptions": {}}
    for language in ("en", "yo"):
        assert is_gap_open("missing_birthdate", with_birthdate, language) is False


# ================= POOL SAFETY =================

def test_gap_closed_only_in_another_language_does_not_resolve_the_pool(monkeypatch):
    monkeypatch.setattr(validation, "get_entities", FakeApi({
        "Q1": entity({"yo": "Ol├│rin"}),
    }))

    open_tasks, resolved = validation.filter_open_tasks([task()], language="yo")

    assert open_tasks == []          # hidden from the Yoruba request
    assert resolved == []            # but the English pool row stays open


def test_gap_closed_in_the_pool_language_resolves_the_pool(monkeypatch):
    monkeypatch.setattr(validation, "get_entities", FakeApi({
        "Q1": entity({POOL_LANGUAGE: "Singer"}),
    }))

    _, resolved = validation.filter_open_tasks([task()], language=POOL_LANGUAGE)

    assert resolved == [("Q1", DESCRIPTION)]


def test_language_independent_gaps_resolve_from_any_language(monkeypatch):
    monkeypatch.setattr(validation, "get_entities", FakeApi({
        "Q1": {"claims": {"P569": [{}]}, "labels": {}, "descriptions": {}},
    }))

    _, resolved = validation.filter_open_tasks(
        [task(task_type="missing_birthdate")], language="yo"
    )

    assert resolved == [("Q1", "missing_birthdate")]


def test_memoized_checks_are_kept_per_language(monkeypatch):
    api = FakeApi({"Q1": entity({"en": "Singer"})})
    monkeypatch.setattr(validation, "get_entities", api)

    english, _ = validation.filter_open_tasks([task()], memoized=True, language="en")
    yoruba, _ = validation.filter_open_tasks([task()], memoized=True, language="yo")
    english_again, _ = validation.filter_open_tasks([task()], memoized=True, language="en")

    assert english == [] and english_again == []
    assert [t["qid"] for t in yoruba] == ["Q1"]
    assert len(api.calls) == 2       # the second English check is memoized


def test_unknown_items_keep_their_gap_language(monkeypatch):
    monkeypatch.setattr(validation, "get_entities", FakeApi({}))
    pooled = {**task(), "gapLanguage": POOL_LANGUAGE}

    open_tasks, resolved = validation.filter_open_tasks([pooled], language="yo")

    assert open_tasks[0]["gapLanguage"] == POOL_LANGUAGE   # never checked in yo
    assert resolved == []


# ================= TASKS =================

ROWS = [{"item": {"value": "http://www.wikidata.org/entity/Q1"}}]


def test_built_tasks_record_the_description_language():
    described = build_tasks(ROWS, "Nigeria", "musicians", DESCRIPTION, language="ha")
    birthdate = build_tasks(ROWS, "Nigeria", "musicians", "missing_birthdate", language="ha")

    assert described[0]["gapLanguage"] == "ha"
    assert birthdate[0]["gapLanguage"] is None


def test_pooled_tasks_report_the_pool_language(temp_db):
    from services.cache_service import get_pool_page
    from tests.test_api import make_task, seed_pool

    key = seed_pool([make_task(task_type=DESCRIPTION)], task_type=DESCRIPTION)
    birth_key = seed_pool([make_task(qid="Q2")])

    assert get_pool_page(key)[0]["gapLanguage"] == POOL_LANGUAGE
    assert get_pool_page(birth_key)[0]["gapLanguage"] is None


# ================= API =================

FINDER = "/api/tasks/?country=Q1033&topic=musicians&type=missing_description"


@pytest.fixture
def client(temp_db, monkeypatch):
    import app as flask_app
    flask_app.app.config["TESTING"] = True
    with flask_app.app.test_client() as c:
        yield c


def test_finder_queries_and_validates_in_the_selected_language(client, monkeypatch):
    queries = []

    def fake_run_query(query):
        queries.append(query)
        return [
            {"item": {"value": "http://www.wikidata.org/entity/Q1"}},
            {"item": {"value": "http://www.wikidata.org/entity/Q2"}},
        ]

    api = FakeApi({
        "Q1": entity({"en": "Singer"}),                 # missing in Hausa
        "Q2": entity({"en": "Singer", "ha": "Mawa╞Öi"}),  # found in Hausa
    })
    monkeypatch.setattr(tasks_routes, "run_query", fake_run_query)
    monkeypatch.setattr(validation, "get_entities", api)

    body = client.get(FINDER + "&lang=ha").get_json()

    assert query_languages(queries[0]) == {"ha"}
    assert "ha" in api.calls[0]["languages"]
    assert [t["qid"] for t in body["tasks"]] == ["Q1"]
    assert body["tasks"][0]["gapLanguage"] == "ha"


def test_finder_any_query_uses_the_selected_language(client, monkeypatch):
    queries = []
    monkeypatch.setattr(
        tasks_routes, "run_query", lambda query: queries.append(query) or []
    )
    monkeypatch.setattr(validation, "get_entities", FakeApi())

    client.get("/api/tasks/?country=Q1033&topic=musicians&type=any&lang=sw")

    assert query_languages(queries[0]) == {"sw"}


def test_pool_fallback_hides_but_keeps_gaps_closed_in_another_language(
    client, monkeypatch
):
    from services.cache_service import count_pool_tasks
    from tests.test_api import make_task, seed_pool

    def wdqs_down(query):
        raise FetchError("WDQS unavailable")

    key = seed_pool(
        [make_task(qid="Q1", task_type=DESCRIPTION),
         make_task(qid="Q2", task_type=DESCRIPTION)],
        country="Nigeria", task_type=DESCRIPTION,
    )
    monkeypatch.setattr(tasks_routes, "run_query", wdqs_down)
    monkeypatch.setattr(validation, "get_entities", FakeApi({
        "Q1": entity({"yo": "Ol├│rin"}),   # closed in Yoruba only
        "Q2": entity({}),                 # missing everywhere
    }))

    body = client.get(FINDER + "&lang=yo").get_json()

    assert [t["qid"] for t in body["tasks"]] == ["Q2"]
    assert body["tasks"][0]["gapLanguage"] == "yo"
    assert count_pool_tasks(key) == 2     # the English gap on Q1 is still open


def test_discovery_finds_description_gaps_in_the_pool_language(temp_db, monkeypatch):
    import discover_tasks
    from tests.test_discover_tasks import seed_combo

    queries = []
    monkeypatch.setattr(
        discover_tasks, "run_query", lambda query: queries.append(query) or []
    )

    key = "Nigeria|musicians|missing_description|"
    seed_combo(key, task_type=DESCRIPTION)
    discover_tasks.refresh_combo(key)

    assert query_languages(queries[0]) == {POOL_LANGUAGE}


def test_pages_pass_the_translated_gap_language_tooltip(client):
    from services import i18n

    client.set_cookie(i18n.COOKIE_NAME, "fr")
    for path in ("/", "/campaigns"):
        body = client.get(path).get_data(as_text=True)
        assert 'data-gap-title="Ajoutez la description en $1"' in body
        assert "ScoutLabels.gapLanguage(task)" in body
        assert "ScoutLabels.wikidataUrl(task)" in body


def test_every_interface_language_translates_the_gap_tooltip():
    from services import i18n

    for language in i18n.available_languages():
        message = i18n.MESSAGES[language.code].get("scout-gap-language")
        assert message and "$1" in message, language.code
