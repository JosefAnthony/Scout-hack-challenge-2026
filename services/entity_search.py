"""Wikidata entity search proxy for Scout inline editor autocomplete.

This module provides a Flask-free interface for searching Wikidata entities
via the wbsearchentities API, with request validation, language support,
structured response formatting, and short-lived caching to reduce
unnecessary API calls.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any, Optional

from services.cache_service import (
    SEARCH_TTL_SECONDS,
    get_cached_search,
    save_search,
)
from utils.wikidata_api import get_api_url, WikidataApiError

#: Maximum length for a search query string.
MAX_QUERY_LENGTH = 200

#: Minimum query length (empty queries are rejected).
MIN_QUERY_LENGTH = 1

#: Required parameter name for the search query.
QUERY_PARAM = "search"

#: Required parameter name for the language code.
LANGUAGE_PARAM = "language"

#: Cache key prefix for entity search results.
ENTITY_SEARCH_CACHE_PREFIX = "entity_search:"


def _make_cache_key(query: str, language: str) -> str:
    """Build a cache key from query and language.

    Keys distinguish between different languages and search queries.
    """
    normalized_query = query.strip().lower()
    normalized_language = language.strip().lower()
    return f"{ENTITY_SEARCH_CACHE_PREFIX}{normalized_language}|{normalized_query}"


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


def search_entities(
    query: str,
    language: Optional[str] = None,
    *,
    cache: bool = True,
) -> dict[str, Any]:
    """Search Wikidata entities and return normalized results.

    Uses the wbsearchentities API to find entities matching the given query.
    Results are cached for subsequent identical requests (same query and language)
    so that repeated searches do not hit the API again until the cache entry
    expires.

    Parameters
    ----------
    query: str
        The search text.
    language: str or None
        Language code (e.g. "en", "de"). Defaults to "en" if not supplied
        or invalid.
    cache: bool
        Whether to use the short-lived cache. Default True.

    Returns a dict with:
    - "entities": list of dicts with "id", "qid", "label", "description" keys
    - "error": error string if the search failed, or None

    The caller should check the "error" key to determine success.
    """
    validated_query = _validate_query(query)
    lang = _validate_language(language)

    # Attempt cache lookup if caching is enabled
    if cache:
        cache_key = _make_cache_key(validated_query, lang)
        cached = get_cached_search(cache_key, max_age_seconds=SEARCH_TTL_SECONDS)
        if cached is not None:
            # Cache hit: return formatted entities
            entities = cached.get("entities", [])
            formatted = [format_entity_for_autocomplete(e) for e in entities]
            return {"entities": formatted, "error": None}

    # Build API parameters and perform the search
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
        qid_match = re.search(r"Q\d+", entity_id)
        qid = qid_match.group(0) if qid_match else entity_id

        label = entity.get("label", "")
        description = entity.get("description", "")

        if label:
            normalized.append(
                {
                    "id": entity_id,
                    "qid": qid,
                    "label": label,
                    "description": description,
                }
            )

    # Cache the result for future identical requests
    if cache:
        cache_key = _make_cache_key(validated_query, lang)
        save_search(cache_key, {"entities": normalized})

    # Format entities for the autocomplete component
    formatted = [format_entity_for_autocomplete(e) for e in normalized]

    return {"entities": formatted, "error": None}