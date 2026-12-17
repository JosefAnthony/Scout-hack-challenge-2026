"""Detect inline edits that would duplicate data already on a Wikidata item."""

import logging
import re
from collections.abc import Mapping
from typing import Any, Callable, Optional

from services.property_catalog import (
    RULE_MISSING_CLAIM,
    RULE_MISSING_DESCRIPTION,
    RULE_MISSING_REFERENCE,
    get_property,
)
from utils.wikidata_api import get_entities

logger = logging.getLogger(__name__)

_DESCRIPTION_KEYS = ("description", "newDescription", "value")
_LANGUAGE_KEYS = ("language", "lang", "gapLanguage")
_REFERENCE_URL_KEYS = (
    "referenceUrl",
    "referenceURL",
    "reference",
    "url",
    "value",
)
_STATEMENT_KEYS = ("statementId", "statement")
_CLAIM_VALUE_KEYS = ("value", "claim", "newValue")
_PROPERTY_KEYS = ("property", "propertyId", "pid", "property_id")
_PROPERTY_ID_PATTERN = re.compile(r"\b(P\d+)\b")


def _text(changes: Any, keys: tuple[str, ...]) -> str:
    if not isinstance(changes, Mapping):
        return ""
    for key in keys:
        value = changes.get(key)
        if value is None:
            continue
        text = str(value).strip()
        if text:
            return text
    return ""


def _has_any_key(changes: Any, keys: tuple[str, ...]) -> bool:
    return isinstance(changes, Mapping) and any(changes.get(key) for key in keys)


def _property_id(task_type: str, changes: Any) -> Optional[str]:
    if isinstance(changes, Mapping):
        for key in _PROPERTY_KEYS:
            match = _PROPERTY_ID_PATTERN.search(str(changes.get(key) or ""))
            if match:
                return match.group(1)
    definition = get_property(task_type)
    return definition.property_id if definition else None


def _has_detection_input(task_type: str, changes: Any) -> bool:
    definition = get_property(task_type)
    rule = definition.generation if definition else None
    if rule and rule.kind == RULE_MISSING_DESCRIPTION:
        return bool(_text(changes, _DESCRIPTION_KEYS))
    if rule and rule.kind == RULE_MISSING_REFERENCE:
        return bool(_text(changes, _REFERENCE_URL_KEYS))
    if rule and rule.kind == RULE_MISSING_CLAIM:
        return bool(_text(changes, _CLAIM_VALUE_KEYS))
    return _has_any_key(
        changes,
        ("description", "newDescription", "referenceUrl", "referenceURL",
         "reference", "claim", "newValue"),
    )


def _normalize(value: Any) -> str:
    return str(value).strip()


def _datavalue(value: Any) -> str:
    if isinstance(value, Mapping):
        if "value" in value:
            return _datavalue(value["value"])
        for key in ("id", "time", "amount", "text"):
            if key in value:
                return _normalize(value[key])
        return ""
    return _normalize(value)


def _snak_values(snaks: Any) -> list[str]:
    if not isinstance(snaks, (list, tuple)):
        return []
    values = []
    for snak in snaks:
        if not isinstance(snak, Mapping):
            continue
        datavalue = snak.get("datavalue")
        if not isinstance(datavalue, Mapping):
            continue
        value = _datavalue(datavalue.get("value"))
        if value:
            values.append(value)
    return values


def _statements(entity: Mapping[str, Any], property_id: Optional[str]) -> list[Any]:
    if not property_id:
        return []
    claims = entity.get("claims") or {}
    statements = claims.get(property_id) or []
    return statements if isinstance(statements, list) else []


def _has_claim(entity: Mapping[str, Any], property_id: str, value: str) -> bool:
    target = _normalize(value)
    for statement in _statements(entity, property_id):
        if not isinstance(statement, Mapping):
            continue
        values = _snak_values([statement.get("mainsnak")])
        if any(_normalize(candidate) == target for candidate in values):
            return True
    return False


def _reference_values(reference: Any) -> list[str]:
    if not isinstance(reference, Mapping):
        return []
    snaks = reference.get("snaks") or {}
    if not isinstance(snaks, Mapping):
        return []
    values = []
    for property_snaks in snaks.values():
        values.extend(_snak_values(property_snaks))
    return values


def _has_reference_url(
    entity: Mapping[str, Any],
    property_id: str,
    statement_id: str,
    url: str,
) -> bool:
    target = _normalize(url)
    statements = _statements(entity, property_id)
    if statement_id:
        statements = [
            statement for statement in statements
            if isinstance(statement, Mapping)
            and _normalize(statement.get("id")) == statement_id
        ]
    for statement in statements:
        if not isinstance(statement, Mapping):
            continue
        references = statement.get("references") or []
        if not isinstance(references, list):
            continue
        for reference in references:
            if any(_normalize(candidate) == target
                   for candidate in _reference_values(reference)):
                return True
    return False


def _has_description(
    entity: Mapping[str, Any], language: str, description: str
) -> bool:
    descriptions = entity.get("descriptions") or {}
    if not isinstance(descriptions, Mapping):
        return False
    entry = descriptions.get(language) or {}
    if not isinstance(entry, Mapping):
        return False
    return _normalize(entry.get("value")) == _normalize(description)


def _match(
    kind: str,
    property_id: Optional[str],
    value: str,
    language: Optional[str] = None,
) -> dict[str, Any]:
    messages = {
        "claim": "The requested claim is already present.",
        "description": "The requested description is already present.",
        "reference": "The requested reference URL is already present.",
    }
    return {
        "kind": kind,
        "property": property_id,
        "value": value,
        "language": language,
        "message": messages[kind],
    }


def find_duplicate(
    entity: Any,
    task_type: str,
    changes: Any,
    language: Optional[str] = None,
) -> Optional[dict[str, Any]]:
    """Return a duplicate match when the requested edit is already present."""
    if not isinstance(entity, Mapping):
        return None

    definition = get_property(task_type)
    rule = definition.generation if definition else None
    kind = rule.kind if rule else None
    property_id = _property_id(task_type, changes)

    if kind == RULE_MISSING_DESCRIPTION or _has_any_key(
        changes, ("description", "newDescription")
    ):
        description = _text(changes, _DESCRIPTION_KEYS)
        target_language = (
            _text(changes, _LANGUAGE_KEYS)
            or language
            or (rule.gap_language() if rule else None)
        )
        if (
            description
            and target_language
            and _has_description(entity, target_language, description)
        ):
            return _match("description", None, description, target_language)

    if kind == RULE_MISSING_REFERENCE or _has_any_key(
        changes, ("referenceUrl", "referenceURL", "reference")
    ):
        url = _text(changes, _REFERENCE_URL_KEYS)
        statement_id = _text(changes, _STATEMENT_KEYS)
        if (
            url
            and property_id
            and _has_reference_url(entity, property_id, statement_id, url)
        ):
            return _match("reference", property_id, url)

    if kind == RULE_MISSING_CLAIM or _has_any_key(
        changes, ("claim", "newValue")
    ):
        value = _text(changes, _CLAIM_VALUE_KEYS)
        if value and property_id and _has_claim(entity, property_id, value):
            return _match("claim", property_id, value)

    return None


def detect_duplicate_edit(
    qid: str,
    task_type: str,
    changes: Any,
    language: Optional[str] = None,
    fetcher: Optional[Callable[..., dict[str, Any]]] = None,
) -> Optional[dict[str, Any]]:
    """Fetch the current item and return a structured already-present result."""
    if not _has_detection_input(task_type, changes):
        return None

    definition = get_property(task_type)
    rule = definition.generation if definition else None
    target_language = (
        language
        or _text(changes, _LANGUAGE_KEYS)
        or (rule.gap_language() if rule and rule.kind == RULE_MISSING_DESCRIPTION
            else None)
    )

    try:
        entities = (fetcher or get_entities)(
            [qid],
            props="claims|descriptions",
            languages=target_language or "en",
        )
    except Exception as exc:
        logger.warning(
            "duplicate_detection_fetch_failed exception_type=%s",
            type(exc).__name__,
        )
        return None

    entity = entities.get(qid) if isinstance(entities, Mapping) else None
    if entity is None:
        return None

    match = find_duplicate(entity, task_type, changes, target_language)
    if match is None:
        return None
    return {
        "status": "already_present",
        "qid": qid,
        "taskType": task_type,
        **match,
    }
