"""Small helper for batched reads from the Wikidata MediaWiki API.

A single wbgetentities call can check up to 50 items at once, which makes it
far cheaper than a SPARQL query. It supplies both the fresh gap state and the
item labels (in the languages requested), so cached tasks never need the
expensive label service.
"""

import logging
import os
import re
import time
from dataclasses import dataclass
from typing import Any, Optional

import requests

logger = logging.getLogger(__name__)

API_URL = "https://www.wikidata.org/w/api.php"
MAX_IDS_PER_BATCH = 50
HEADERS = {
    "User-Agent": "WikidataTaskFinder/1.0 (https://www.wikidata.org)"
}


def get_api_url():
    """Return the configured wbgetentities endpoint, defaulting to Wikidata."""
    return (os.environ.get("SCOUT_WIKIDATA_API_URL", API_URL).strip() or API_URL)


class WikidataApiError(Exception):
    """Raised when the Wikidata API could not be queried successfully."""


@dataclass
class EntityLabel:
    """Normalized label from Wikidata."""
    language: str
    value: str


@dataclass
class EntityDescription:
    """Normalized description from Wikidata."""
    language: str
    value: str


@dataclass
class EntityReference:
    """Normalized reference from a Wikidata claim."""
    property_id: str
    value: str
    snaktype: str


@dataclass
class EntityClaim:
    """Normalized claim from Wikidata."""
    property_id: str
    mainsnak: dict[str, Any]
    references: list[EntityReference]
    rank: str


@dataclass
class EntityRevision:
    """Revision metadata from Wikidata."""
    revision_id: Optional[int]
    timestamp: Optional[str]
    user: Optional[str]


@dataclass
class WikidataEntity:
    """Normalized Wikidata entity for internal use."""
    qid: str
    labels: dict[str, EntityLabel]
    descriptions: dict[str, EntityDescription]
    claims: dict[str, list[EntityClaim]]
    revision: Optional[EntityRevision]
    last_rev_id: Optional[int]
    modified: Optional[str]


def _normalize_label(label: dict[str, Any]) -> EntityLabel:
    return EntityLabel(language=label.get("language", ""), value=label.get("value", ""))


def _normalize_description(description: dict[str, Any]) -> EntityDescription:
    return EntityDescription(language=description.get("language", ""), value=description.get("value", ""))


def _normalize_reference(ref: dict[str, Any], property_id: str) -> EntityReference:
    mainsnak = ref.get("snaks", {}).get("P854", [{}])[0] if "snaks" in ref else {}
    value = ""
    if mainsnak.get("datavalue"):
        value = mainsnak["datavalue"].get("value", "")
    return EntityReference(
        property_id=property_id,
        value=str(value),
        snaktype=mainsnak.get("snaktype", ""),
    )


def _normalize_claim(property_id: str, claim: dict[str, Any]) -> EntityClaim:
    mainsnak = claim.get("mainsnak", {})
    references = []
    for ref in claim.get("references", []):
        for prop_id, snaks in ref.get("snaks", {}).items():
            for snak in snaks:
                if snak.get("datavalue"):
                    references.append(EntityReference(
                        property_id=prop_id,
                        value=str(snak["datavalue"].get("value", "")),
                        snaktype=snak.get("snaktype", ""),
                    ))
    return EntityClaim(
        property_id=property_id,
        mainsnak=mainsnak,
        references=references,
        rank=claim.get("rank", "normal"),
    )


def _normalize_revision(entity: dict[str, Any]) -> Optional[EntityRevision]:
    lastrevid = entity.get("lastrevid")
    modified = entity.get("modified")
    return EntityRevision(
        revision_id=lastrevid if isinstance(lastrevid, int) else None,
        timestamp=modified if isinstance(modified, str) else None,
        user=None,  # Not directly available from wbgetentities
    )


def _normalize_entity(raw: dict[str, Any]) -> Optional[WikidataEntity]:
    """Normalize a raw Wikidata entity into a structured WikidataEntity."""
    if not isinstance(raw, dict) or "missing" in raw:
        return None

    qid = raw.get("id", "")
    if not qid:
        return None

    # Normalize labels
    labels = {}
    for lang, label in raw.get("labels", {}).items():
        if isinstance(label, dict) and "value" in label:
            labels[lang] = _normalize_label(label)

    # Normalize descriptions
    descriptions = {}
    for lang, desc in raw.get("descriptions", {}).items():
        if isinstance(desc, dict) and "value" in desc:
            descriptions[lang] = _normalize_description(desc)

    # Normalize claims
    claims = {}
    for prop_id, claims_list in raw.get("claims", {}).items():
        if isinstance(claims_list, list):
            claims[prop_id] = [_normalize_claim(prop_id, c) for c in claims_list if isinstance(c, dict)]

    # Normalize revision metadata
    revision = _normalize_revision(raw)

    return WikidataEntity(
        qid=qid,
        labels=labels,
        descriptions=descriptions,
        claims=claims,
        revision=revision,
        last_rev_id=raw.get("lastrevid") if isinstance(raw.get("lastrevid"), int) else None,
        modified=raw.get("modified") if isinstance(raw.get("modified"), str) else None,
    )


def fetch_entity(qid: str, languages: str = "en") -> Optional[WikidataEntity]:
    """Fetch and normalize a single Wikidata entity by QID.

    Retrieves labels, descriptions, claims with references, and revision metadata.

    Args:
        qid: Wikidata entity ID (e.g., "Q12345")
        languages: Comma-separated language codes for labels/descriptions

    Returns:
        Normalized WikidataEntity or None if entity not found/missing.

    Raises:
        WikidataApiError: On API errors, timeouts, or malformed responses.
    """
    if not qid or not re.fullmatch(r"Q\d{1,19}", qid):
        return None

    # Fetch with info, claims, descriptions, labels for full metadata
    entities = _fetch_batch(
        [qid],
        props="claims|descriptions|labels|info",
        languages=languages,
    )
    raw = entities.get(qid)
    return _normalize_entity(raw) if raw else None


def get_entities(qids, props="claims|descriptions|labels", languages="en"):
    """Return a dict of qid -> entity for the requested items.

    Missing or deleted items are omitted. Callers should treat a missing entry
    as 'unknown' rather than 'resolved'.
    """
    unique_qids = list(dict.fromkeys(str(qid) for qid in (qids or []) if qid))
    entities = {}

    for start in range(0, len(unique_qids), MAX_IDS_PER_BATCH):
        batch = unique_qids[start:start + MAX_IDS_PER_BATCH]
        entities.update(_fetch_batch(batch, props, languages))

    return entities


def _fetch_batch(qids, props, languages):

    params = {
        "action": "wbgetentities",
        "ids": "|".join(qids),
        "props": props,
        "languages": languages,
        "format": "json",
    }

    for attempt in range(3):

        try:
            response = requests.get(
                get_api_url(), params=params, headers=HEADERS, timeout=20
            )

            if response.status_code == 200:
                try:
                    data = response.json()
                    raw = data.get("entities", {})
                except (ValueError, AttributeError, TypeError) as e:
                    raise WikidataApiError(f"Malformed Wikidata API response: {e}")

                return {
                    qid: entity
                    for qid, entity in raw.items()
                    if isinstance(entity, dict) and "missing" not in entity
                }

            if response.status_code in (429, 500, 502, 503):
                wait = 2 * (attempt + 1)
                logger.warning(
                    "Wikidata API %s — retrying in %ss (attempt %s/3)",
                    response.status_code, wait, attempt + 1
                )
                time.sleep(wait)
                continue

            raise WikidataApiError(
                f"Wikidata API error {response.status_code}: "
                f"{response.text[:200]}"
            )

        except requests.RequestException as e:
            wait = 2 * (attempt + 1)
            logger.warning(
                "Wikidata API request failed: %s — retrying in %ss (attempt %s/3)",
                e, wait, attempt + 1
            )
            time.sleep(wait)

    raise WikidataApiError("Wikidata API unavailable after 3 attempts")
