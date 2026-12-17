"""Wikidata entity search proxy for Scout inline editor autocomplete.

This module provides a Flask-free interface for searching Wikidata entities
via the wbsearchentities API, with request validation, language support,
and structured response formatting for the frontend autocomplete component.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, Optional

import requests

from utils.wikidata_api import get_api_url, WikidataApiError

#: Maximum length for a search query string.
MAX_QUERY_LENGTH = 200

#: Minimum query length (empty queries are rejected).
MIN_QUERY_LENGTH = 1

#: Required parameter name for the search query.
QUERY_PARAM = "search"

#: Required parameter name for the language code.
LANGUAGE_PARAM = "language"


class EntitySearchError(ValueError):
    """Raised when the search request cannot be processed."""


def _validate_query(query: Any) -> str:
    """Validate and normalize the search query string.

    Returns the stripped query if valid.
    Raises EntitySearchError if the query is invalid.
    """
    if not isinstance(query, str):
        raise EntitySearchError("Search query must be a string.")
    stripped = query.strip()
    if not stripped:
        raise EntitySearchError("Search query is required.")
    if len(stripped) < MIN_QUERY_LENGTH:
        raise EntitySearchError(
            f"Search query is too short (minimum {MIN_QUERY_LENGTH} character)."
        )
    if len(stripped) > MAX_QUERY_LENGTH:
        raise EntitySearchError(
            f"Search query is too long (maximum {MAX_QUERY_LENGTH} characters)."
        )
    return stripped


def _validate_language(language: Any) -> str:
    """Validate and normalize the language code.

    Returns the lowercase language code if valid, or falls back to "en".
    """
    if not isinstance(language, str):
        return "en"
    stripped = language.strip().lower()
    if not stripped:
        return "en"
    # Basic validation: language codes are typically 2-3 letters
    # or have a region suffix like "en-US"
    if re.fullmatch(r"[a-z]{2,3}(-[a-z]{2})?", stripped) or stripped == "en":
        return stripped
    return "en"


def _build_search_params(
    query: str,
    language: str,
) -> dict[str, str]:
    """Build the parameter dict for the wbsearchentities API call."""
    return {
        "action": "wbsearchentities",
        "search": query,
        "language": language,
        "format": "json",
        "limit": "20",
    }


def search_entities(
    query: str,
    language: Optional[str] = None,
) -> dict[str, Any]:
    """Search Wikidata entities and return normalized results.

    Uses the wbsearchentities API to find entities matching the given query.
    The results are normalized into a format suitable for the Scout frontend
    autocomplete component.

    Returns a dict with:
    - "entities": list of dicts with "id", "label", "description" keys
    - "error": error string if the search failed, or None

    The caller should check the "error" key to determine success.
    """
    validated_query = _validate_query(query)
    lang = _validate_language(language)

    params = _build_search_params(validated_query, lang)

    try:
        api_url = get_api_url()
        response = requests.get(
            api_url,
            params=params,
            headers={"User-Agent": "Scout/1.0"},
            timeout=30,
        )
        response.raise_for_status()
    except requests.Timeout:
        return {"entities": [], "error": "Wikidata API request timed out."}
    except requests.ConnectionError:
        return {"entities": [], "error": "Could not connect to Wikidata API."}
    except requests.HTTPError as exc:
        # Map known HTTP status codes to user-friendly messages
        status = exc.response.status_code if exc.response else 0
        if status == 429:
            return {"entities": [], "error": "Wikidata API rate limit exceeded."}
        if status >= 500:
            return {"entities": [], "error": "Wikidata API server error."}
        return {"entities": [], "error": f"Wikidata API error: {exc}"}
    except WikidataApiError as exc:
        return {"entities": [], "error": str(exc)}
    except Exception as exc:
        return {"entities": [], "error": f"Unexpected error: {exc}"}

    # Parse the response
    try:
        data = response.json()
    except (ValueError, AttributeError):
        return {"entities": [], "error": "Malformed Wikidata API response."}

    raw_entities = data.get("search", [])
    if not isinstance(raw_entities, list):
        return {"entities": [], "error": "Unexpected Wikidata API response format."}

    # Normalize entities into the expected format
    normalized: list[dict[str, Any]] = []
    for entity in raw_entities:
        if not isinstance(entity, dict):
            continue
        entity_id = entity.get("id", "")
        # Extract the QID from the full ID (e.g., "Q42" from "http://www.wikidata.org/entity/Q42")
        qid_match = re.search(r"Q\d+", entity_id)
        qid = qid_match.group(0) if qid_match else entity_id

        label = entity.get("label", "")
        description = entity.get("description", "")

        # Only include entities that have at least a label
        if label:
            normalized.append(
                {
                    "id": entity_id,
                    "qid": qid,
                    "label": label,
                    "description": description,
                }
            )

    return {"entities": normalized, "error": None}


def format_entity_for_autocomplete(entity: dict[str, Any]) -> dict[str, Any]:
    """Format a single entity for the autocomplete dropdown.

    Returns a dict with keys the frontend expects:
    - "value": the display label
    - "data-qid": the Wikidata QID
    - "data-description": optional description
    """
    qid = entity.get("qid", "")
    label = entity.get("label", "")
    description = entity.get("description", "")

    result: dict[str, Any] = {
        "value": label,
        "data-qid": qid,
    }
    if description:
        result["data-description"] = description
    return result