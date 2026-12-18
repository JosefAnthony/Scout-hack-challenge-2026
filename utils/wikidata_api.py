"""Small helper for batched reads from the Wikidata MediaWiki API.

A single wbgetentities call can check up to 50 items at once, which makes it
far cheaper than a SPARQL query. It supplies both the fresh gap state and the
item labels (in the languages requested), so cached tasks never need the
expensive label service.
"""

import logging
import os
import time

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

    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code  # The API's own error code, when it sent one.


def get_entities(qids, props="claims|descriptions|labels", languages="en",
                 attempts=3, timeout=20):
    """Return a dict of qid -> entity for the requested items.

    Missing or deleted items are omitted. Callers should treat a missing entry
    as 'unknown' rather than 'resolved'.
    """
    unique_qids = list(dict.fromkeys(str(qid) for qid in (qids or []) if qid))
    entities = {}

    for start in range(0, len(unique_qids), MAX_IDS_PER_BATCH):
        batch = unique_qids[start:start + MAX_IDS_PER_BATCH]
        entities.update(_fetch_batch(batch, props, languages, attempts, timeout))

    return entities


def _fetch_batch(qids, props, languages, attempts, timeout):

    params = {
        "action": "wbgetentities",
        "ids": "|".join(qids),
        "props": props,
        "languages": languages,
        "format": "json",
    }

    for attempt in range(attempts):

        try:
            response = requests.get(
                get_api_url(), params=params, headers=HEADERS, timeout=timeout
            )

            if response.status_code == 200:
                try:
                    data = response.json()
                    # API errors arrive with status 200 and no entities; they
                    # must not look like a list of missing items.
                    if "error" in data:
                        code = data["error"].get("code")
                        raise WikidataApiError(f"Wikidata API error: {code}", code)
                    raw = data["entities"]
                except (ValueError, KeyError, AttributeError, TypeError) as e:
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
                if attempt + 1 < attempts:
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
            if attempt + 1 < attempts:
                time.sleep(wait)

    raise WikidataApiError(f"Wikidata API unavailable after {attempts} attempt(s)")
