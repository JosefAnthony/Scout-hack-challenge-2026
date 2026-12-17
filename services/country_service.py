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

# Continents with stable Wikidata QIDs. Other regions only appear in the finder
# once refresh_countries() has cached at least one member country for them.
REGIONS = (
    AFRICA,
    {"qid": "Q48", "name": "Asia", "iso2": None},
    {"qid": "Q46", "name": "Europe", "iso2": None},
    {"qid": "Q49", "name": "North America", "iso2": None},
    {"qid": "Q18", "name": "South America", "iso2": None},
    {"qid": "Q55643", "name": "Oceania", "iso2": None},
    {"qid": "Q51", "name": "Antarctica", "iso2": None},
)
REGIONS_BY_QID = {region["qid"]: region for region in REGIONS}
MAX_REGION_COUNTRIES = 100

COUNTRIES_QUERY = """
SELECT ?country ?countryLabel ?code ?region WHERE {
  ?country wdt:P31 wd:Q3624078.
  OPTIONAL { ?country wdt:P297 ?code. }
  OPTIONAL { ?country wdt:P30 ?region. }
  SERVICE wikibase:label { bd:serviceParam wikibase:language "en". }
}
ORDER BY ?countryLabel
LIMIT 1000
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
def _region_entry(region):
    return {**region, "kind": "region"}


def get_regions():
    """Return regions whose country membership is cached; Africa uses the seed."""
    ensure_schema()
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT DISTINCT region_qid FROM country_regions"
        ).fetchall()
    finally:
        conn.close()

    cached_region_qids = {row["region_qid"] for row in rows}
    cached_region_qids.add(AFRICA["qid"])
    return [
        _region_entry(region)
        for region in REGIONS
        if region["qid"] in cached_region_qids
    ]


def get_countries(include_africa=True, include_regions=False):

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

    if countries:
        if include_regions:
            regions = get_regions()
        elif include_africa:
            regions = [_region_entry(AFRICA)]
        else:
            regions = []
        return regions + countries

    return countries


# ================= REFRESH COUNTRY CACHE =================
def refresh_countries():

    data = run_query(COUNTRIES_QUERY)

    countries_by_qid = {}
    region_memberships = set()

    for row in data:
        qid = row["country"]["value"].split("/")[-1]
        name = (row.get("countryLabel", {}).get("value") or "").strip()
        iso2 = (row.get("code", {}).get("value") or "").strip().upper() or None

        if not re.fullmatch(r"Q\d+", qid):
            continue
        if not name or name == qid:
            continue

        countries_by_qid[qid] = {"qid": qid, "name": name, "iso2": iso2}
        region_value = ((row.get("region") or {}).get("value") or "").strip()
        region_qid = region_value.rsplit("/", 1)[-1]
        if region_qid in REGIONS_BY_QID:
            region_memberships.add((qid, region_qid))

    countries = list(countries_by_qid.values())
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
    cursor.executemany(
        "INSERT INTO country_regions (country_qid, region_qid) VALUES (?, ?)",
        sorted(region_memberships),
    )
    conn.commit()
    conn.close()

    logger.info(
        "Refreshed country cache: %s countries, %s region memberships",
        len(countries),
        len(region_memberships),
    )
    return countries


def resolve_region(value):
    """Resolve a continent name, slug, Wikidata QID, or ``wd:`` QID."""
    if not value:
        return None

    value = str(value).strip()
    qid = value.upper().removeprefix("WD:")
    if qid in REGIONS_BY_QID:
        return _region_entry(REGIONS_BY_QID[qid])

    slug = _slug(value)
    return next(
        (
            _region_entry(region)
            for region in REGIONS
            if _slug(region["name"]) == slug
        ),
        None,
    )


def get_region_countries(value):
    """Return at most ``MAX_REGION_COUNTRIES`` cached members of a region.

    Membership is populated by ``refresh_countries`` from Wikidata's country
    continent (P30) claims. Africa remains available from the bundled African
    country cache until a fresh membership cache has been collected.
    """
    region = resolve_region(value)
    if not region:
        return []

    ensure_schema()
    conn = get_connection()
    try:
        rows = conn.execute(
            """
            SELECT c.qid, c.name, c.iso2
            FROM country_regions AS cr
            JOIN countries AS c ON c.qid = cr.country_qid
            WHERE cr.region_qid = ?
            ORDER BY c.name COLLATE NOCASE
            LIMIT ?
            """,
            (region["qid"], MAX_REGION_COUNTRIES + 1),
        ).fetchall()
    finally:
        conn.close()

    if len(rows) > MAX_REGION_COUNTRIES:
        raise ValueError(
            f"{region['name']} has more than {MAX_REGION_COUNTRIES} cached "
            "countries and cannot be queried as a region."
        )
    if rows:
        return [_row_to_country(row) for row in rows]
    if region["qid"] == AFRICA["qid"]:
        return get_african_countries()[:MAX_REGION_COUNTRIES]
    return []


# ================= RESOLVE A COUNTRY REFERENCE =================
def resolve_country(value):

    if not value:
        return None

    value = str(value).strip()

    if value.lower() in ("all", "all_countries", "all countries") or value.upper() == "ALL":
        return ALL_COUNTRIES

    region = resolve_region(value)
    if region:
        return region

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
