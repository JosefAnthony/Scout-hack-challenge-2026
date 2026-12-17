import datetime as dt
import json

import pytest

from services import edit_service
from services import reference_service
from services.reference_mapping import (
    GREGORIAN_CALENDAR_MODEL,
    PRECISION_DAY,
    PRECISION_MONTH,
    PRECISION_YEAR,
    REFERENCE_URL_PROPERTY,
    RETRIEVAL_DATE_PROPERTY,
    SOURCE_TITLE_PROPERTY,
    ReferenceEditorModel,
    ReferenceMappingError,
    build_reference,
    build_reference_snak_list,
    build_reference_snaks,
    build_reference_url_snak,
    build_retrieval_date_snak,
    build_source_title_snak,
    build_wikibase_reference,
    build_wikibase_time_value,
    map_reference_to_snaks,
    parse_reference_model,
)


def _assert_time_datavalue(
    time_value,
    expected_time,
    expected_precision,
):
    assert time_value == {
        "time": expected_time,
        "timezone": 0,
        "before": 0,
        "after": 0,
        "precision": expected_precision,
        "calendarmodel": GREGORIAN_CALENDAR_MODEL,
    }


def test_reference_url_maps_to_p854_string_snak():
    snak = build_reference_url_snak("  https://example.org/source?x=1  ")

    assert snak == {
        "snaktype": "value",
        "property": REFERENCE_URL_PROPERTY,
        "datavalue": {
            "value": "https://example.org/source?x=1",
            "type": "string",
        },
    }


@pytest.mark.parametrize(
    "value",
    [
        None,
        "",
        "   ",
        42,
        "not-a-url",
        "ftp://example.org/source",
        "javascript:alert(1)",
        "https://",
        "/relative/path",
    ],
)
def test_invalid_reference_urls_are_rejected(value):
    with pytest.raises(ReferenceMappingError):
        build_reference_url_snak(value)


def test_source_title_maps_to_monolingualtext_snak():
    snak = build_source_title_snak("  Example Source Title  ")

    assert snak == {
        "snaktype": "value",
        "property": SOURCE_TITLE_PROPERTY,
        "datavalue": {
            "value": {
                "text": "Example Source Title",
                "language": "en",
            },
            "type": "monolingualtext",
        },
    }

    localized = build_source_title_snak("Titre", language="fr")
    assert localized["datavalue"]["value"] == {
        "text": "Titre",
        "language": "fr",
    }

    mapped = build_source_title_snak({
        "text": "Titel",
        "language": "de",
    })
    assert mapped["datavalue"]["value"] == {
        "text": "Titel",
        "language": "de",
    }


@pytest.mark.parametrize("title", [None, "", "   "])
def test_blank_or_missing_source_title_is_omitted(title):
    assert build_source_title_snak(title) is None


def test_invalid_source_title_and_language_are_rejected():
    with pytest.raises(ReferenceMappingError):
        build_source_title_snak(42)
    with pytest.raises(ReferenceMappingError):
        build_source_title_snak("Title", language="")
    with pytest.raises(ReferenceMappingError):
        build_source_title_snak("Title", language=123)


@pytest.mark.parametrize(
    "value,expected_time,expected_precision",
    [
        ("2026-12-17", "+2026-12-17T00:00:00Z", PRECISION_DAY),
        ("2026-12", "+2026-12-00T00:00:00Z", PRECISION_MONTH),
        ("2026", "+2026-00-00T00:00:00Z", PRECISION_YEAR),
        ("2026/12/17", "+2026-12-17T00:00:00Z", PRECISION_DAY),
        (
            "2026-12-17T14:30:00Z",
            "+2026-12-17T00:00:00Z",
            PRECISION_DAY,
        ),
        (dt.date(2026, 12, 17), "+2026-12-17T00:00:00Z", PRECISION_DAY),
        (
            dt.datetime(2026, 12, 17, 9, 15),
            "+2026-12-17T00:00:00Z",
            PRECISION_DAY,
        ),
    ],
)
def test_retrieval_date_maps_to_wikibase_time_snak(
    value,
    expected_time,
    expected_precision,
):
    snak = build_retrieval_date_snak(value)

    assert snak["snaktype"] == "value"
    assert snak["property"] == RETRIEVAL_DATE_PROPERTY
    assert snak["datavalue"]["type"] == "time"
    _assert_time_datavalue(
        snak["datavalue"]["value"],
        expected_time,
        expected_precision,
    )


def test_retrieval_date_accepts_component_mapping_and_precision_override():
    snak = build_retrieval_date_snak({
        "year": 2026,
        "month": 12,
        "day": 17,
    })
    _assert_time_datavalue(
        snak["datavalue"]["value"],
        "+2026-12-17T00:00:00Z",
        PRECISION_DAY,
    )

    year_precision = build_retrieval_date_snak(
        "2026-12-17",
        precision=PRECISION_YEAR,
    )
    _assert_time_datavalue(
        year_precision["datavalue"]["value"],
        "+2026-00-00T00:00:00Z",
        PRECISION_YEAR,
    )

    from_payload = build_retrieval_date_snak({
        "date": "2026-12-17",
        "precision": PRECISION_MONTH,
    })
    _assert_time_datavalue(
        from_payload["datavalue"]["value"],
        "+2026-12-00T00:00:00Z",
        PRECISION_MONTH,
    )

    wikibase_time = build_wikibase_time_value("2026")
    _assert_time_datavalue(
        wikibase_time,
        "+2026-00-00T00:00:00Z",
        PRECISION_YEAR,
    )


@pytest.mark.parametrize("value", [None, "", "   "])
def test_missing_or_blank_retrieval_date_is_omitted(value):
    assert build_retrieval_date_snak(value) is None


@pytest.mark.parametrize(
    "value",
    [
        "2026-02-30",
        "2026-13-01",
        "2026-00",
        "2026-13",
        "0000",
        "0000-01-01",
        "not-a-date",
        20261217,
        {"year": 2026, "month": 13},
        {"year": 2026, "month": 2, "day": 30},
    ],
)
def test_invalid_retrieval_dates_are_rejected(value):
    with pytest.raises(ReferenceMappingError):
        build_retrieval_date_snak(value)


def test_invalid_precision_requests_are_rejected():
    with pytest.raises(ReferenceMappingError):
        build_retrieval_date_snak("2026", precision=PRECISION_DAY)
    with pytest.raises(ReferenceMappingError):
        build_retrieval_date_snak("2026-12", precision=PRECISION_DAY)
    with pytest.raises(ReferenceMappingError):
        build_retrieval_date_snak("2026-12-17", precision=12)
    with pytest.raises(ReferenceMappingError):
        build_retrieval_date_snak("2026-12-17", precision=True)


def test_url_only_reference_omits_optional_snaks():
    reference = build_wikibase_reference({
        "referenceUrl": "https://example.org/only-url",
    })

    assert reference == {
        "snaks": {
            REFERENCE_URL_PROPERTY: [{
                "snaktype": "value",
                "property": REFERENCE_URL_PROPERTY,
                "datavalue": {
                    "value": "https://example.org/only-url",
                    "type": "string",
                },
            }],
        },
        "snaks-order": [REFERENCE_URL_PROPERTY],
    }


def test_url_and_title_reference_includes_p854_and_p1476():
    reference = build_wikibase_reference(
        reference_url="https://example.org/titled",
        source_title="Example Source",
    )

    assert list(reference["snaks"]) == [
        REFERENCE_URL_PROPERTY,
        SOURCE_TITLE_PROPERTY,
    ]
    assert reference["snaks-order"] == [
        REFERENCE_URL_PROPERTY,
        SOURCE_TITLE_PROPERTY,
    ]
    assert reference["snaks"][SOURCE_TITLE_PROPERTY][0]["datavalue"] == {
        "value": {"text": "Example Source", "language": "en"},
        "type": "monolingualtext",
    }


def test_url_and_date_reference_includes_p854_and_p813():
    reference = build_reference(
        url="https://example.org/dated",
        retrieved="2026-12-17",
    )

    assert reference["snaks-order"] == [
        REFERENCE_URL_PROPERTY,
        RETRIEVAL_DATE_PROPERTY,
    ]
    _assert_time_datavalue(
        reference["snaks"][RETRIEVAL_DATE_PROPERTY][0]["datavalue"]["value"],
        "+2026-12-17T00:00:00Z",
        PRECISION_DAY,
    )


def test_complete_reference_maps_all_three_fields_and_is_json_serializable():
    payload = {
        "referenceUrl": "https://example.org/complete",
        "sourceTitle": "Complete Source",
        "retrievalDate": "2026-12-17",
    }
    reference = build_wikibase_reference(payload)

    assert reference["snaks-order"] == [
        REFERENCE_URL_PROPERTY,
        SOURCE_TITLE_PROPERTY,
        RETRIEVAL_DATE_PROPERTY,
    ]
    assert set(reference["snaks"]) == {
        REFERENCE_URL_PROPERTY,
        SOURCE_TITLE_PROPERTY,
        RETRIEVAL_DATE_PROPERTY,
    }
    for property_snaks in reference["snaks"].values():
        assert len(property_snaks) == 1
        snak = property_snaks[0]
        assert snak["snaktype"] == "value"
        assert snak["property"] in reference["snaks"]
    assert json.loads(json.dumps(reference)) == reference

    snaks = build_reference_snaks(payload)
    assert snaks == reference["snaks"]
    assert map_reference_to_snaks(payload) == snaks
    assert len(build_reference_snak_list(payload)) == 3


def test_blank_optional_fields_are_omitted_in_combination():
    reference = build_wikibase_reference({
        "referenceUrl": "https://example.org/blank-options",
        "sourceTitle": "   ",
        "retrievalDate": "",
    })

    assert reference["snaks-order"] == [REFERENCE_URL_PROPERTY]
    assert reference["snaks"] == build_reference_snaks(
        reference_url="https://example.org/blank-options"
    )


def test_reference_payload_aliases_nested_shapes_and_model():
    payload = {
        "changes": {
            "statement": "Q42$statement-1",
            "reference_url": "https://example.org/nested",
            "source_title": "Nested Source",
            "retrieved_at": "2026-12-17",
            "language": "fr",
        }
    }
    model = parse_reference_model(payload)

    assert isinstance(model, ReferenceEditorModel)
    assert model.reference_url == "https://example.org/nested"
    assert model.url == "https://example.org/nested"
    assert model.source_title == "Nested Source"
    assert model.title == "Nested Source"
    assert model.retrieval_date == "2026-12-17"
    assert model.retrieved == "2026-12-17"
    assert model.language == "fr"

    reference = model.to_wikibase_reference()
    assert reference["snaks"][SOURCE_TITLE_PROPERTY][0]["datavalue"] == {
        "value": {"text": "Nested Source", "language": "fr"},
        "type": "monolingualtext",
    }
    assert model.to_snaks() == reference["snaks"]

    nested_title_only = build_reference_snaks({
        "reference": {
            "url": "https://example.org/reference-object",
            "title": "Reference Object Title",
            "accessDate": "2025",
        }
    })
    assert list(nested_title_only) == [
        REFERENCE_URL_PROPERTY,
        SOURCE_TITLE_PROPERTY,
        RETRIEVAL_DATE_PROPERTY,
    ]
    _assert_time_datavalue(
        nested_title_only[RETRIEVAL_DATE_PROPERTY][0]["datavalue"]["value"],
        "+2025-00-00T00:00:00Z",
        PRECISION_YEAR,
    )

    direct_model = ReferenceEditorModel(
        reference_url="https://example.org/model",
        source_title="Model Title",
        retrieval_date="2026-12-17",
    )
    assert build_reference_snaks(direct_model) == direct_model.to_snaks()


def test_reference_mapping_requires_a_reference_url_and_valid_payload_type():
    with pytest.raises(ReferenceMappingError):
        build_reference_snaks({
            "sourceTitle": "No URL",
            "retrievalDate": "2026-12-17",
        })
    with pytest.raises(ReferenceMappingError):
        parse_reference_model(["not", "a", "mapping"])
    with pytest.raises(ReferenceMappingError):
        build_reference_snaks(source_title="No URL")


def test_mapping_is_reusable_from_edit_service_and_alias_module():
    assert reference_service.build_reference_snaks is build_reference_snaks
    assert edit_service.build_reference_snaks is build_reference_snaks
    assert edit_service.build_wikibase_reference is build_wikibase_reference
