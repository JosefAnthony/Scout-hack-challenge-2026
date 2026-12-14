import json
import logging
import re
import sqlite3

from database.db import get_connection, ensure_schema, BASE_DIR
from utils.fetcher import FetchError, run_query

logger = logging.getLogger(__name__)

SEED_PATH = BASE_DIR / "data" / "seed_countries.json"

AFRICA = {"qid": "Q15", "name": "Africa", "iso2": None}
ALL_COUNTRIES = {"qid": "ALL", "name": "All countries", "iso2": None}

COUNTRIES_QUERY = """
SELECT ?country ?countryLabel ?code WHERE {
  ?country wdt:P31 wd:Q3624078.
  OPTIONAL { ?country wdt:P297 ?code. }
  SERVICE wikibase:label { bd:serviceParam wikibase:language "en". }
}
ORDER BY ?countryLabel
"""


def _load_seed():
    try:
        with open(SEED_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError) as e:
        logger.error("Could not load country seed file: %s", e)
        return []


def get_african_countries():
    """Return the bundled African country list for Africa-only cache sweeps."""
    return _load_seed()


def _row_to_country(row):
    qid = row["qid"]
    name = row["name"]
    iso2 = row["iso2"]
    return {"qid": qid, "name": name, "iso2": iso2}


def _slug(name):
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


# ================= READ COUNTRIES (DB first, seed fallback) =================
def get_countries(include_africa=True):

    ensure_schema()

    countries = []

    try:
        conn = get_connection()
        rows = conn.execute(
            "SELECT qid, name, iso2 FROM countries ORDER BY name COLLATE NOCASE"
        ).fetchall()
        conn.close()
        countries = [_row_to_country(r) for r in rows]
    except sqlite3.Error as e:
        logger.error("Could not read countries from database: %s", e)

    if not countries:
        logger.info("No countries in database — using bundled seed list")
        countries = _load_seed()

    if include_africa and countries:
        return [AFRICA] + countries

    return countries


# ================= REFRESH COUNTRY CACHE =================
def refresh_countries():

    data = run_query(COUNTRIES_QUERY)

    countries = []

    for row in data:
        qid = row["country"]["value"].split("/")[-1]
        name = (row.get("countryLabel", {}).get("value") or "").strip()
        iso2 = (row.get("code", {}).get("value") or "").strip().upper() or None

        if not re.fullmatch(r"Q\d+", qid):
            continue
        if not name or name == qid:
            continue

        countries.append({"qid": qid, "name": name, "iso2": iso2})

    countries.sort(key=lambda c: c["name"].casefold())

    if len(countries) < 100:
        raise FetchError(
            f"Suspiciously few countries returned ({len(countries)}) — "
            "keeping the previous cache"
        )

    ensure_schema()

    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM countries")
    cursor.executemany(
        "INSERT INTO countries (qid, name, iso2) VALUES (?, ?, ?)",
        [(c["qid"], c["name"], c["iso2"]) for c in countries]
    )
    conn.commit()
    conn.close()

    logger.info("Refreshed country cache: %s countries", len(countries))
    return countries


# ================= RESOLVE A COUNTRY REFERENCE =================
def resolve_country(value):

    if not value:
        return None

    value = str(value).strip()

    if value.lower() in ("all", "all_countries", "all countries") or value.upper() == "ALL":
        return ALL_COUNTRIES

    if value.lower() in ("africa", "q15", "wd:q15"):
        return AFRICA

    qid = value.upper().removeprefix("WD:")
    if not re.fullmatch(r"Q\d+", qid):
        qid = None

    slug = _slug(value)

    for country in get_countries(include_africa=False):

        if qid and country["qid"] == qid:
            return country
        if country["name"].lower() == value.lower():
            return country
        if _slug(country["name"]) == slug:
            return country

    return None
