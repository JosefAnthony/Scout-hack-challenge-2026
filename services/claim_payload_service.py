"""Build validated Wikibase statement payloads for supported claim properties."""

from copy import deepcopy
from datetime import date
import json
import re
from urllib.parse import urlsplit


ENTITY_ID_PATTERN = re.compile(r"Q[1-9][0-9]*\Z")
PROPERTY_ID_PATTERN = re.compile(r"P[1-9][0-9]*\Z")
DATE_PATTERN = re.compile(r"[0-9]{4}(?:-[0-9]{2}(?:-[0-9]{2})?)?\Z")
GREGORIAN_CALENDAR = "http://www.wikidata.org/entity/Q1985727"


class ClaimPayloadError(ValueError):
    """Raised when claim input cannot form a valid Wikibase statement."""


def _validate_entity_id(value, field_name="entity_id"):
    if not isinstance(value, str) or not ENTITY_ID_PATTERN.fullmatch(value):
        raise ClaimPayloadError(f"{field_name} must be a valid Wikidata item ID")
    return value


def _validate_property_id(value):
    if not isinstance(value, str) or not PROPERTY_ID_PATTERN.fullmatch(value):
        raise ClaimPayloadError("Reference properties must be valid Wikidata property IDs")
    return value


def _build_time_value(value):
    if not isinstance(value, str) or not DATE_PATTERN.fullmatch(value):
        raise ClaimPayloadError("Date must use YYYY, YYYY-MM, or YYYY-MM-DD format")

    parts = value.split("-")
    year = int(parts[0])
    if year < 1:
        raise ClaimPayloadError("Date year must be between 0001 and 9999")

    if len(parts) == 1:
        precision = 9
        time_value = f"+{year:04d}-00-00T00:00:00Z"
    elif len(parts) == 2:
        month = int(parts[1])
        try:
            date(year, month, 1)
        except ValueError as exc:
            raise ClaimPayloadError("Date contains an invalid month") from exc
        precision = 10
        time_value = f"+{year:04d}-{month:02d}-00T00:00:00Z"
    else:
        month, day = int(parts[1]), int(parts[2])
        try:
            parsed = date(year, month, day)
        except ValueError as exc:
            raise ClaimPayloadError("Date is not a valid calendar date") from exc
        precision = 11
        time_value = f"+{parsed.year:04d}-{parsed.month:02d}-{parsed.day:02d}T00:00:00Z"

    return {
        "value": {
            "time": time_value,
            "timezone": 0,
            "before": 0,
            "after": 0,
            "precision": precision,
            "calendarmodel": GREGORIAN_CALENDAR,
        },
        "type": "time",
    }


def _build_entity_value(value):
    qid = _validate_entity_id(value, "value")
    return {
        "value": {
            "entity-type": "item",
            "numeric-id": int(qid[1:]),
            "id": qid,
        },
        "type": "wikibase-entityid",
    }


def _build_url_value(value):
    if not isinstance(value, str) or not value or value != value.strip():
        raise ClaimPayloadError("Official website must be a valid HTTP or HTTPS URL")
    try:
        parsed = urlsplit(value)
        valid = (
            parsed.scheme.lower() in {"http", "https"}
            and bool(parsed.hostname)
            and not any(char.isspace() for char in value)
        )
        if parsed.port is not None and not (1 <= parsed.port <= 65535):
            valid = False
    except ValueError:
        valid = False
    if not valid:
        raise ClaimPayloadError("Official website must be a valid HTTP or HTTPS URL")
    return {"value": value, "type": "string"}


def _validate_references(references):
    if references is None:
        return []
    if not isinstance(references, list):
        raise ClaimPayloadError("references must be a list of reference blocks")

    validated = []
    for reference in references:
        if not isinstance(reference, dict):
            raise ClaimPayloadError("Each reference must be an object")
        snaks = reference.get("snaks")
        order = reference.get("snaks-order")
        if not isinstance(snaks, dict) or not snaks:
            raise ClaimPayloadError("Each reference must contain non-empty snaks")
        if (
            not isinstance(order, list)
            or not all(isinstance(property_id, str) for property_id in order)
            or set(order) != set(snaks)
            or len(order) != len(snaks)
        ):
            raise ClaimPayloadError("Reference snaks-order must list each snak property once")

        clean_snaks = {}
        for property_id, property_snaks in snaks.items():
            _validate_property_id(property_id)
            if not isinstance(property_snaks, list) or not property_snaks:
                raise ClaimPayloadError("Reference property snaks must be non-empty lists")
            clean_property_snaks = []
            for snak in property_snaks:
                if not isinstance(snak, dict) or snak.get("property") != property_id:
                    raise ClaimPayloadError("Reference snak property must match its property key")
                snaktype = snak.get("snaktype")
                if not isinstance(snaktype, str) or snaktype not in {"value", "somevalue", "novalue"}:
                    raise ClaimPayloadError("Reference snak has an invalid snaktype")
                if snaktype == "value":
                    if not isinstance(snak.get("datatype"), str) or not snak["datatype"]:
                        raise ClaimPayloadError("Value reference snaks require a datatype")
                    datavalue = snak.get("datavalue")
                    if not isinstance(datavalue, dict) or "value" not in datavalue or not datavalue.get("type"):
                        raise ClaimPayloadError("Value reference snaks require a valid datavalue")
                clean_property_snaks.append(deepcopy(snak))
            clean_snaks[property_id] = clean_property_snaks

        validated.append({"snaks": clean_snaks, "snaks-order": list(order)})
    return validated


def _build_claim_payload(entity_id, property_id, datatype, datavalue, references=None):
    entity_id = _validate_entity_id(entity_id)
    references = _validate_references(references)
    statement = {
        "type": "statement",
        "rank": "normal",
        "mainsnak": {
            "snaktype": "value",
            "property": property_id,
            "datatype": datatype,
            "datavalue": datavalue,
        },
    }
    if references:
        statement["references"] = references

    data = {"claims": {property_id: [statement]}}
    return {
        "action": "wbeditentity",
        "id": entity_id,
        "data": json.dumps(data, ensure_ascii=False, separators=(",", ":")),
        "format": "json",
    }


def build_birthdate_claim(entity_id, date_value, references=None):
    """Build a P569 date-of-birth claim from YYYY[-MM[-DD]] input."""
    return _build_claim_payload(
        entity_id, "P569", "time", _build_time_value(date_value), references
    )


def build_genre_claim(entity_id, genre_qid, references=None):
    """Build a P136 genre claim pointing to a Wikidata item."""
    return _build_claim_payload(
        entity_id, "P136", "wikibase-item", _build_entity_value(genre_qid), references
    )


def build_official_website_claim(entity_id, url, references=None):
    """Build a P856 official-website claim from an HTTP(S) URL."""
    return _build_claim_payload(
        entity_id, "P856", "url", _build_url_value(url), references
    )


def build_place_of_birth_claim(entity_id, place_qid, references=None):
    """Build a P19 place-of-birth claim pointing to a Wikidata item."""
    return _build_claim_payload(
        entity_id, "P19", "wikibase-item", _build_entity_value(place_qid), references
    )


def build_url_reference(source_url):
    """Build a P854 reference block from an optional HTTP(S) source URL."""
    if source_url is None:
        return None

    try:
        url_value = _build_url_value(source_url)["value"]
    except ClaimPayloadError as exc:
        raise ClaimPayloadError(
            "Reference URL must be a valid HTTP or HTTPS URL"
        ) from exc

    return {
        "snaks": {
            "P854": [{
                "snaktype": "value",
                "property": "P854",
                "datatype": "url",
                "datavalue": {
                    "value": url_value,
                    "type": "string",
                },
            }]
        },
        "snaks-order": ["P854"],
    }


def build_task_claim(entity_id, task_type, value, source_url=None):
    """Build a supported task claim with an optional URL reference."""
    builders = {
        "missing_birthdate": build_birthdate_claim,
        "missing_genre": build_genre_claim,
        "missing_official_website": build_official_website_claim,
    }

    builder = builders.get(task_type)
    if builder is None:
        raise ClaimPayloadError("Unsupported claim task type")

    reference = build_url_reference(source_url)
    references = [reference] if reference is not None else None

    return builder(entity_id, value, references=references)
