"""Build safe Wikidata API payloads for adding statement references."""

import json
import re

_STATEMENT_GUID = re.compile(
    r"Q[1-9][0-9]*\$[0-9a-fA-F]{8}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)
_PROPERTY_ID = re.compile(r"P[1-9][0-9]*")


def build_reference_payload(claim_guid, reference_snaks):
    """Build parameters for wbsetreference without replacing existing data.

    reference_snaks maps Wikidata property IDs to lists of snaks.
    The Wikidata API appends these snaks as a new reference.
    """
    if not isinstance(claim_guid, str) or not _STATEMENT_GUID.fullmatch(claim_guid):
        raise ValueError("Invalid Wikidata statement GUID")

    if not isinstance(reference_snaks, dict) or not reference_snaks:
        raise ValueError("Reference snaks must be a non-empty mapping")

    for property_id, snaks in reference_snaks.items():
        if not isinstance(property_id, str) or not _PROPERTY_ID.fullmatch(property_id):
            raise ValueError(f"Invalid reference property ID: {property_id}")

        if not isinstance(snaks, list) or not snaks:
            raise ValueError(f"Reference property {property_id} must have snaks")

        for snak in snaks:
            if not isinstance(snak, dict):
                raise ValueError("Each reference snak must be an object")

            if snak.get("property") != property_id:
                raise ValueError(
                    f"Snak property must match reference property {property_id}"
                )

            snaktype = snak.get("snaktype")
            if snaktype not in ("value", "somevalue", "novalue"):
                raise ValueError("Invalid reference snak type")

            if snaktype == "value":
                if not isinstance(snak.get("datatype"), str) or not snak["datatype"]:
                    raise ValueError("Value snaks must include a datatype")

                datavalue = snak.get("datavalue")
                if (
                    not isinstance(datavalue, dict)
                    or "value" not in datavalue
                    or not isinstance(datavalue.get("type"), str)
                ):
                    raise ValueError("Value snaks must include a valid datavalue")
            else:
                if "datavalue" in snak:
                    raise ValueError("Non-value snaks must not include a datavalue")
                if "datatype" in snak and not isinstance(snak["datatype"], str):
                    raise ValueError("Snak datatype must be a string")

    return {
        "action": "wbsetreference",
        "statement": claim_guid,
        "snaks": json.dumps(reference_snaks, ensure_ascii=False),
        "snaks-order": json.dumps(list(reference_snaks)),
        "format": "json",
    }
