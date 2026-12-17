import json

import pytest

from services.reference_payload_service import build_reference_payload


CLAIM_GUID = "Q42$F078E8A0-8A58-4A5B-9D3B-123456789ABC"

REFERENCE_SNAKS = {
    "P854": [
        {
            "snaktype": "value",
            "property": "P854",
            "datatype": "url",
            "datavalue": {
                "value": "https://example.org/source",
                "type": "string",
            },
        }
    ],
    "P813": [
        {
            "snaktype": "value",
            "property": "P813",
            "datatype": "time",
            "datavalue": {
                "value": {
                    "time": "+2026-12-18T00:00:00Z",
                    "timezone": 0,
                    "before": 0,
                    "after": 0,
                    "precision": 11,
                    "calendarmodel": "http://www.wikidata.org/entity/Q1985727",
                },
                "type": "time",
            },
        }
    ],
}


def test_build_reference_payload_targets_exact_statement_guid():
    payload = build_reference_payload(CLAIM_GUID, REFERENCE_SNAKS)

    assert payload["action"] == "wbsetreference"
    assert payload["statement"] == CLAIM_GUID
    assert json.loads(payload["snaks"]) == REFERENCE_SNAKS
    assert json.loads(payload["snaks-order"]) == ["P854", "P813"]
    assert payload["format"] == "json"


@pytest.mark.parametrize(
    "claim_guid",
    [
        "",
        "Q42",
        "Q42$not-a-guid",
        "Q0$F078E8A0-8A58-4A5B-9D3B-123456789ABC",
        "P42$F078E8A0-8A58-4A5B-9D3B-123456789ABC",
        "Q42$F078E8A0-8A58-4A5B-9D3B-123456789AB",
        None,
        42,
    ],
)
def test_build_reference_payload_rejects_malformed_claim_guids(claim_guid):
    with pytest.raises(ValueError, match="statement GUID"):
        build_reference_payload(claim_guid, REFERENCE_SNAKS)


@pytest.mark.parametrize("reference_snaks", [None, {}, [], "P854"])
def test_build_reference_payload_rejects_empty_or_invalid_snaks(reference_snaks):
    with pytest.raises(ValueError):
        build_reference_payload(CLAIM_GUID, reference_snaks)


def test_build_reference_payload_rejects_malformed_snaks():
    invalid_snaks = {
        "P854": [
            {
                "snaktype": "value",
                "property": "P854",
                "datatype": "url",
            }
        ]
    }

    with pytest.raises(ValueError, match="datavalue"):
        build_reference_payload(CLAIM_GUID, invalid_snaks)


def test_build_reference_payload_does_not_replace_existing_references():
    existing_references = [
        {
            "hash": "existing-reference-hash",
            "snaks": {"P854": [{"snaktype": "value"}]},
            "snaks-order": ["P854"],
        }
    ]
    statement = {
        "id": CLAIM_GUID,
        "mainsnak": {"snaktype": "value", "property": "P27"},
        "references": existing_references,
    }

    payload = build_reference_payload(CLAIM_GUID, REFERENCE_SNAKS)

    assert statement["id"] == payload["statement"]
    assert statement["references"] == existing_references
    assert "claims" not in payload
    assert "references" not in payload
    assert "reference" not in payload

def test_build_reference_payload_accepts_novalue_snak_without_datatype():
    reference_snaks = {
        "P212": [
            {
                "snaktype": "novalue",
                "property": "P212",
            }
        ]
    }

    payload = build_reference_payload(CLAIM_GUID, reference_snaks)

    assert json.loads(payload["snaks"]) == reference_snaks
    assert json.loads(payload["snaks-order"]) == ["P212"]

