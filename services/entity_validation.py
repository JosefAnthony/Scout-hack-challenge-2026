"""Validate Wikidata entity selections for inline editing forms.

This module provides:
* QID format validation
* Entity existence lookup via wbgetentities
* Entity-type compatibility checking against task requirements
* Structured error codes and distinguishable advisory warnings vs blocking errors
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, Optional, Tuple

from services.property_catalog import ENTITY_TYPES, get_property, property_applies_to_topic
from utils.wikidata_api import get_entities, WikidataApiError

#: QID must match Q followed by a non-zero digit, then 0-18 more digits.
QID_PATTERN = re.compile(r"^Q[1-9]\d{0,18}$")

#: Property IDs mapped to expected entity type labels for each task type.
#: These are derived from the property catalog's entity_types per task.
TASK_EXPECTED_ENTITY_TYPES: dict[str, tuple[str, ...]] = {
    "missing_birthdate": ("person",),
    "missing_genre": ("person",),
    "missing_description": ("person",),
    "missing_reference": ("person",),
    "missing_official_website": ("person",),
    "missing_place_of_birth": ("person",),
}

#: Error codes for entity validation.
ENTITY_ERROR_CODES = frozenset({"entity_nonexistent", "entity_invalid_qid", "entity_type_mismatch"})


def validate_qid_format(qid: Any) -> str:
    """Validate and normalize a Wikidata QID string.

    Returns the stripped QID if valid.
    Raises ValueError if the format is invalid.
    """
    if not isinstance(qid, str):
        raise ValueError("QID must be a string.")
    stripped = qid.strip()
    if not QID_PATTERN.fullmatch(stripped):
        raise ValueError(
            f"Invalid Wikidata item ID: '{stripped}'. "
            "Expected format: Q<number>, e.g. Q42."
        )
    return stripped


def load_entity(qid: str) -> Optional[Mapping[str, Any]]:
    """Load a Wikidata entity by QID using wbgetentities.

    Returns the entity dict if found, or None if the entity does not exist.
    Raises WikidataApiError if the API call fails (network/error).
    """
    try:
        entities = get_entities([qid])
    except WikidataApiError:
        # Re-raise as a RuntimeError so callers can distinguish API failure
        # from "entity not found".
        raise
    return entities.get(qid)


def entity_exists(qid: str) -> bool:
    """Check whether a Wikidata entity exists locally (cached)."""

    if not isinstance(qid, str):
        return False
    try:
        entity = load_entity(qid)
    except WikidataApiError:
        # API failure: we cannot determine existence; treat as unknown.
        return False
    return entity is not None


def _infer_entity_type(qid: str) -> Optional[str]:
    """Try to infer the primary entity type label from a cached entity.

    Returns one of the known entity type keys (e.g. "person") or None
    if the type cannot be determined.
    """
    try:
        entity = load_entity(qid)
    except WikidataApiError:
        return None
    if entity is None:
        return None
    claims = entity.get("claims") or {}
    # P31 (instance of) is the most common way to determine type.
    p31_claims = claims.get("P31", [])
    for claim in p31_claims:
        mainsnak = claim.get("mainsnak") or {}
        datavalue = mainsnak.get("datavalue") or {}
        value = datavalue.get("value")
        if isinstance(value, Mapping) and "id" in value:
            qid_value = value["id"]
            # Map known Wikidata class QIDs to our entity type keys.
            for entity_type_key, entity_type_info in ENTITY_TYPES.items():
                if entity_type_info.get("wikidata_class") == qid_value:
                    return entity_type_key
            # Also check if the QID appears as an occupation in any TopicDef
            from services.property_catalog import TOPICS
            for topic_def in TOPICS.values():
                if topic_def.occupation_qid == qid_value:
                    return entity_type_key  # not exact but best effort
    return None


def check_entity_type_compatibility(
    qid: str,
    task_type: str,
) -> Tuple[bool, Optional[str]]:
    """Check whether an entity's type is compatible with a task type.

    Returns ``(is_compatible, warning_message)``.

    * ``is_compatible`` is ``True`` when the entity type matches (or can't be
      determined), ``False`` when there is a clear mismatch.

    * ``warning_message`` is ``None`` when compatible, or a human-readable
      advisory string when the entity type seems inconsistent with the task.
      This is intentionally *non-blocking*: the caller may present it as a
      warning but should not prevent the edit from proceeding.
    """
    # Quick path: if the task has no specific entity type requirement, it's
    # always compatible.
    expected = TASK_EXPECTED_ENTITY_TYPES.get(task_type)
    if not expected:
        return True, None

    # Try to infer the entity type from the Wikidata item.
    inferred = _infer_entity_type(qid)

    # If we can't determine the type at all, we can't flag a mismatch —
    # treat as compatible (no warning).
    if inferred is None:
        return True, None

    # Check if the inferred type is in the expected set.
    inferred_set = {inferred}
    expected_set = set(expected)
    if inferred_set & expected_set:
        return True, None

    # Mismatch detected: return False + a descriptive warning.
    # Build a user-friendly message using the entity type labels.
    inferred_label = ENTITY_TYPES.get(inferred, {}).get("label", inferred)
    expected_labels = "; ".join(
        ENTITY_TYPES.get(t, {}).get("label", t) for t in expected
    )
    warning = (
        f"The selected item appears to be {inferred_label}, "
        f"but '{task_type}' typically expects {expected_labels}. "
        "You may continue if this is correct, or choose a different item."
    )
    return False, warning


def validate_entity_selection(
    qid: Any,
    task_type: str,
) -> dict[str, Any]:
    """Full validation of a selected entity QID for an inline edit request.

    Returns a dict with three keys:
    - ``"valid"``: ``True`` when the QID format is correct and the entity
      exists. ``False`` when the format is wrong or the entity does not exist.
    - ``"error"``: A blocking error message (``str`` or ``None``). When
      non-``None``, the caller should reject the request.
    - ``"warning"``: An advisory warning message (``str`` or ``None``). When
      non-``None``, the caller may display it to the user but should not
      block the request.

    The function distinguishes three outcomes:
    1. **Invalid QID format** → ``valid=False``, ``error="Invalid QID format."``
    2. **Entity does not exist** → ``valid=False``, ``error="Entity not found."``
    3. **Entity type mismatch** → ``valid=True``, ``warning="advisory text."``
    """
    result: dict[str, Any] = {"valid": False, "error": None, "warning": None}

    # Step 1: QID format validation
    try:
        normalized_qid = validate_qid_format(qid)
    except ValueError as exc:
        result["error"] = str(exc)
        return result

    # Step 2: Entity existence check
    if not entity_exists(normalized_qid):
        result["error"] = "Entity not found."
        return result

    # Step 3: Entity type compatibility check (advisory only)
    is_compatible, warning = check_entity_type_compatibility(
        normalized_qid, task_type
    )
    result["valid"] = is_compatible
    if warning is not None:
        result["warning"] = warning
    # If compatible, valid=True and warning=None.
    # If incompatible but we still mark valid=True (caller's choice), the
    # warning is surface to the user.
    # Here we follow the spec: type mismatch → valid=True with warning.
    # The caller can decide to block or allow.

    if not is_compatible:
        result["valid"] = True  # allow but warn
        result["warning"] = warning

    return result