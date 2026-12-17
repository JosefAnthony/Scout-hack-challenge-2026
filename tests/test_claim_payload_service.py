import json

import pytest

from services.claim_payload_service import (
    ClaimPayloadError,
    build_birthdate_claim,
    build_genre_claim,
    build_official_website_claim,
    build_place_of_birth_claim,
)


def get_statement(payload):
    assert payload["action"] == "wbeditentity"
    assert payload["id"] == "Q42"
    assert payload["format"] == "json"

    data = json.loads(payload["data"])
    return data["claims"]


@pytest.mark.parametrize(
    ("date_value", "expected_time", "precision"),
    [
        ("1980", "+1980-00-00T00:00:00Z", 9),
        ("1980-04", "+1980-04-00T00:00:00Z", 10),
        ("1980-04-15", "+1980-04-15T00:00:00Z", 11),
    ],
)
def test_birthdate_claim_builds_correct_time_value(
    date_value, expected_time, precision
):
    claims = get_statement(build_birthdate_claim("Q42", date_value))
    statement = claims["P569"][0]
    mainsnak = statement["mainsnak"]

    assert statement["type"] == "statement"
    assert statement["rank"] == "normal"
    assert mainsnak["property"] == "P569"
    assert mainsnak["datatype"] == "time"
    assert mainsnak["datavalue"]["type"] == "time"
    assert mainsnak["datavalue"]["value"] == {
        "time": expected_time,
        "timezone": 0,
        "before": 0,
        "after": 0,
        "precision": precision,
        "calendarmodel": (
            "http://www.wikidata.org/entity/Q1985727"
        ),
    }


@pytest.mark.parametrize("date_value", ["0000", "1980-13", "1980-02-30", "1980-1", "not-a-date"])
def test_birthdate_claim_rejects_invalid_dates(date_value):
    with pytest.raises(ClaimPayloadError):
        build_birthdate_claim("Q42", date_value)


def test_genre_claim_builds_entity_reference():
    claims = get_statement(build_genre_claim("Q42", "Q188451"))
    mainsnak = claims["P136"][0]["mainsnak"]

    assert mainsnak["property"] == "P136"
    assert mainsnak["datatype"] == "wikibase-item"
    assert mainsnak["datavalue"] == {
        "value": {
            "entity-type": "item",
            "numeric-id": 188451,
            "id": "Q188451",
        },
        "type": "wikibase-entityid",
    }


def test_place_of_birth_claim_builds_entity_reference():
    claims = get_statement(build_place_of_birth_claim("Q42", "Q60"))
    mainsnak = claims["P19"][0]["mainsnak"]

    assert mainsnak["property"] == "P19"
    assert mainsnak["datatype"] == "wikibase-item"
    assert mainsnak["datavalue"] == {
        "value": {
            "entity-type": "item",
            "numeric-id": 60,
            "id": "Q60",
        },
        "type": "wikibase-entityid",
    }


def test_official_website_claim_builds_url_value():
    claims = get_statement(
        build_official_website_claim("Q42", "https://example.org/about")
    )
    mainsnak = claims["P856"][0]["mainsnak"]

    assert mainsnak["property"] == "P856"
    assert mainsnak["datatype"] == "url"
    assert mainsnak["datavalue"] == {
        "value": "https://example.org/about",
        "type": "string",
    }


@pytest.mark.parametrize(
    "url",
    [
        "",
        "example.org",
        "ftp://example.org",
        "https://",
        "https://example.org/path with spaces",
    ],
)
def test_official_website_claim_rejects_invalid_urls(url):
    with pytest.raises(ClaimPayloadError):
        build_official_website_claim("Q42", url)


@pytest.mark.parametrize(
    "builder_args",
    [
        ("birthdate", ("not-a-qid", "1980")),
        ("genre", ("Q42", "P136")),
        ("place", ("Q42", "Q0")),
        ("website", ("Q42", "javascript:alert(1)")),
    ],
)
def test_claim_builders_reject_invalid_values(builder_args):
    builder_name, args = builder_args
    builders = {
        "birthdate": build_birthdate_claim,
        "genre": build_genre_claim,
        "place": build_place_of_birth_claim,
        "website": build_official_website_claim,
    }

    with pytest.raises(ClaimPayloadError):
        builders[builder_name](*args)


def test_claim_builder_embeds_and_preserves_references():
    reference = {
        "snaks": {
            "P248": [{
                "snaktype": "value",
                "property": "P248",
                "datatype": "wikibase-item",
                "datavalue": {
                    "value": {
                        "entity-type": "item",
                        "numeric-id": 123,
                        "id": "Q123",
                    },
                    "type": "wikibase-entityid",
                },
            }]
        },
        "snaks-order": ["P248"],
    }

    payload = build_genre_claim("Q42", "Q188451", [reference])
    statement = get_statement(payload)["P136"][0]

    assert statement["references"] == [reference]
    assert reference["snaks-order"] == ["P248"]


def test_claim_builder_rejects_invalid_references():
    with pytest.raises(ClaimPayloadError):
        build_genre_claim("Q42", "Q188451", [{"snaks": {}, "snaks-order": []}])


@pytest.mark.parametrize("entity_id", ["Q0", "P31", "42", "", None])
def test_claim_builder_rejects_invalid_target_entity(entity_id):
    with pytest.raises(ClaimPayloadError):
        build_birthdate_claim(entity_id, "1980")

@pytest.mark.parametrize(
    "reference",
    [
        {"snaks": {"P248": []}, "snaks-order": [[]]},
        {
            "snaks": {
                "P248": [{
                    "snaktype": [],
                    "property": "P248",
                }]
            },
            "snaks-order": ["P248"],
        },
    ],
)
def test_claim_builder_rejects_malformed_reference_values(reference):
    with pytest.raises(ClaimPayloadError):
        build_genre_claim("Q42", "Q188451", [reference])
