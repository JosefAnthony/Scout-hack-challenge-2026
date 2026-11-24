import logging
import time

import requests

logger = logging.getLogger(__name__)

# WDQS is rate-limited and occasionally times out. Two bounded attempts keep a
# failed background batch from blocking the next filter selection for two
# minutes, while still retrying transient 429/5xx responses.
QUERY_TIMEOUT_SECONDS = 20
QUERY_RETRIES = 2


class FetchError(Exception):
    """Raised when the Wikidata Query Service could not be queried successfully."""


def run_query(query):

    if not query or not query.strip():
        raise FetchError("Empty SPARQL query")

    url = "https://query.wikidata.org/sparql"

    headers = {
        "Accept": "application/sparql-results+json",
        "User-Agent": "WikidataTaskFinder/1.0 (https://www.wikidata.org)"
    }

    retries = QUERY_RETRIES

    for attempt in range(retries):

        try:

            response = requests.get(
                url,
                params={"query": query},
                headers=headers,
                timeout=QUERY_TIMEOUT_SECONDS
            )

            # ================= SUCCESS =================
            if response.status_code == 200:

                try:
                    data = response.json()
                except ValueError as e:
                    raise FetchError(f"Malformed JSON response from WDQS: {e}")

                try:
                    return data["results"]["bindings"]
                except (KeyError, TypeError) as e:
                    raise FetchError(f"Unexpected WDQS response shape: {e}")

            # ================= RATE LIMITS / TRANSIENT SERVER ERRORS =================
            if response.status_code in [429, 502, 503]:

                wait_time = 5 * (attempt + 1)

                logger.warning(
                    "SPARQL error %s — retrying in %ss (attempt %s/%s)",
                    response.status_code, wait_time, attempt + 1, retries
                )

                time.sleep(wait_time)

                continue

            # ================= PERMANENT ERRORS (malformed query etc.) =================
            raise FetchError(
                f"SPARQL error {response.status_code}: {response.text[:200]}"
            )

        except requests.RequestException as e:

            wait_time = 5 * (attempt + 1)

            logger.warning(
                "Fetch error: %s — retrying in %ss (attempt %s/%s)",
                e, wait_time, attempt + 1, retries
            )

            time.sleep(wait_time)

    raise FetchError("All retries failed — Wikidata Query Service is unreachable")
