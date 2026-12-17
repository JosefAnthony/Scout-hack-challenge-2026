import logging
import os
import time

import requests

from utils.user_agent import get_user_agent

logger = logging.getLogger(__name__)

WDQS_URL = "https://query.wikidata.org/sparql"

# WDQS is rate-limited and occasionally times out. Two bounded attempts keep a
# failed background batch from blocking the next filter selection for two
# minutes, while still retrying transient 429/5xx responses.
DEFAULT_QUERY_TIMEOUT_SECONDS = 20
QUERY_TIMEOUT_SECONDS = DEFAULT_QUERY_TIMEOUT_SECONDS
QUERY_RETRIES = 2

WDQS_TIMEOUT_ENV = "SCOUT_WDQS_TIMEOUT_SECONDS"


def _get_query_timeout() -> float:
    """Read the WDQS query timeout from the environment, with validation."""
    raw = os.environ.get(WDQS_TIMEOUT_ENV)
    if not raw:
        return DEFAULT_QUERY_TIMEOUT_SECONDS
    try:
        value = float(raw)
    except ValueError:
        logger.warning(
            "%s=%r is not a valid number; using default %s",
            WDQS_TIMEOUT_ENV, raw, DEFAULT_QUERY_TIMEOUT_SECONDS,
        )
        return DEFAULT_QUERY_TIMEOUT_SECONDS
    if value <= 0:
        logger.warning(
            "%s=%r must be positive; using default %s",
            WDQS_TIMEOUT_ENV, raw, DEFAULT_QUERY_TIMEOUT_SECONDS,
        )
        return DEFAULT_QUERY_TIMEOUT_SECONDS
    return value


def get_wdqs_url():
    """Return the configured WDQS endpoint, defaulting to public Wikidata."""
    return (os.environ.get("SCOUT_WDQS_URL", WDQS_URL).strip() or WDQS_URL)


class FetchError(Exception):
    """Raised when the Wikidata Query Service could not be queried successfully."""


def _classify_status(status_code: int) -> str:
    """Classify HTTP status code into telemetry categories."""
    if status_code == 200:
        return "success"
    if status_code == 429:
        return "rate_limited"
    if 500 <= status_code < 600:
        return "server_error"
    return "client_error"


def _classify_exception(exc: Exception) -> str:
    """Classify request exception into telemetry categories."""
    if isinstance(exc, requests.Timeout):
        return "timeout"
    if isinstance(exc, requests.ConnectionError):
        return "connection_error"
    return "request_exception"


def _log_telemetry(
    attempt: int,
    retries: int,
    status_class: str,
    status_code: int | None,
    elapsed_ms: int,
    is_retry: bool,
    final: bool = False,
):
    """Log structured telemetry for WDQS requests."""
    logger.info(
        "wdqs_telemetry attempt=%d retries=%d status_class=%s status_code=%s elapsed_ms=%d is_retry=%s final=%s",
        attempt,
        retries,
        status_class,
        status_code,
        elapsed_ms,
        is_retry,
        final,
    )


def run_query(query):

    if not query or not query.strip():
        raise FetchError("Empty SPARQL query")

    url = get_wdqs_url()

    headers = {
        "Accept": "application/sparql-results+json",
        "User-Agent": get_user_agent()
    }

    retries = QUERY_RETRIES
    total_elapsed_ms = 0

    for attempt in range(retries):
        attempt_num = attempt + 1
        is_retry = attempt > 0
        start_time = time.perf_counter()

        try:
            timeout = _get_query_timeout()
            response = requests.get(
                url,
                params={"query": query},
                headers=headers,
                timeout=timeout
            )

            elapsed_ms = int((time.perf_counter() - start_time) * 1000)
            total_elapsed_ms += elapsed_ms
            status_class = _classify_status(response.status_code)

            # ================= SUCCESS =================
            if response.status_code == 200:

                try:
                    data = response.json()
                except ValueError as e:
                    _log_telemetry(
                        attempt_num, retries, "malformed_json", response.status_code,
                        elapsed_ms, is_retry, final=True
                    )
                    raise FetchError(f"Malformed JSON response from WDQS: {e}")

                try:
                    result = data["results"]["bindings"]
                except (KeyError, TypeError) as e:
                    _log_telemetry(
                        attempt_num, retries, "unexpected_shape", response.status_code,
                        elapsed_ms, is_retry, final=True
                    )
                    raise FetchError(f"Unexpected WDQS response shape: {e}")

                _log_telemetry(
                    attempt_num, retries, status_class, response.status_code,
                    elapsed_ms, is_retry, final=True
                )
                return result

            # ================= RATE LIMITS / TRANSIENT SERVER ERRORS =================
            if response.status_code in [429, 502, 503]:

                wait_time = 5 * (attempt + 1)

                _log_telemetry(
                    attempt_num, retries, status_class, response.status_code,
                    elapsed_ms, is_retry
                )

                logger.warning(
                    "SPARQL error %s — retrying in %ss (attempt %s/%s)",
                    response.status_code, wait_time, attempt_num, retries
                )

                time.sleep(wait_time)

                continue

            # ================= PERMANENT ERRORS (malformed query etc.) =================
            _log_telemetry(
                attempt_num, retries, status_class, response.status_code,
                elapsed_ms, is_retry, final=True
            )
            raise FetchError(
                f"SPARQL error {response.status_code}: {response.text[:200]}"
            )

        except requests.RequestException as e:

            elapsed_ms = int((time.perf_counter() - start_time) * 1000)
            total_elapsed_ms += elapsed_ms
            exc_class = _classify_exception(e)

            _log_telemetry(
                attempt_num, retries, exc_class, None,
                elapsed_ms, is_retry
            )

            wait_time = 5 * (attempt + 1)

            logger.warning(
                "Fetch error: %s — retrying in %ss (attempt %s/%s)",
                e, wait_time, attempt_num, retries
            )

            time.sleep(wait_time)

    _log_telemetry(
        retries, retries, "all_retries_failed", None,
        total_elapsed_ms, True, final=True
    )
    raise FetchError("All retries failed — Wikidata Query Service is unreachable")
