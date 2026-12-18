import sqlite3

import pytest

from database.db import ensure_schema
from services import country_service
from utils.fetcher import FetchError


def wdqs_binding(qid, label, code=None, region=None):
    row = {"country": {"value": f"http://www.wikidata.org/entity/{qid}"},
           "countryLabel": {"value": label}}
    if code:
        row["code"] = {"value": code}
    if region:
        row["region"] = {"value": f"http://www.wikidata.org/entity/{region}"}
    return row


def cache_country(conn, qid, name, iso2=None, region=None):
    conn.execute(
        "INSERT INTO countries (qid, name, iso2) VALUES (?, ?, ?)",
        (qid, name, iso2),
    )
    if region:
        conn.execute(
            "INSERT INTO country_regions (country_qid, region_qid) VALUES (?, ?)",
            (qid, region),
        )


# ================= READING COUNTRIES =================

def test_get_countries_falls_back_to_seed_when_db_empty(temp_db):

    countries = country_service.get_countries(include_africa=False)

    assert len(countries) >= 50
    assert any(c["qid"] == "Q1033" for c in countries)
    assert any(c["name"] == "Kenya" for c in countries)


def test_get_countries_includes_africa_entry_first(temp_db):

    countries = country_service.get_countries()

    assert countries[0]["qid"] == "Q15"
    assert countries[0]["name"] == "Africa"


def test_get_countries_prefers_database_over_seed(temp_db):

    conn = sqlite3.connect(temp_db)
    conn.execute("CREATE TABLE IF NOT EXISTS countries (qid TEXT PRIMARY KEY, name TEXT NOT NULL, iso2 TEXT)")
    conn.execute("INSERT INTO countries VALUES ('Q999', 'Testopia', 'XX')")
    conn.commit()
    conn.close()

    countries = country_service.get_countries(include_africa=False)

    assert len(countries) == 1
    assert countries[0]["name"] == "Testopia"


def test_get_countries_lists_cached_regions_before_countries(temp_db):

    ensure_schema()
    conn = sqlite3.connect(temp_db)
    cache_country(conn, "Q148", "China", "CN", region="Q48")
    conn.commit()
    conn.close()

    countries = country_service.get_countries(include_regions=True)

    assert [c["qid"] for c in countries[:2]] == ["Q15", "Q48"]
    assert countries[2]["qid"] == "Q148"
    assert countries[0]["kind"] == countries[1]["kind"] == "region"


def test_get_regions_keeps_africa_available_without_a_membership_cache(temp_db):

    regions = country_service.get_regions()

    assert [region["qid"] for region in regions] == ["Q15"]


# ================= REFRESHING COUNTRIES =================

def test_refresh_countries_rejects_suspiciously_short_lists(temp_db, monkeypatch):

    rows = [wdqs_binding("Q1033", "Nigeria", "NG"), wdqs_binding("Q114", "Kenya", "KE")]
    monkeypatch.setattr(country_service, "run_query", lambda q: rows)

    # Below the safety threshold of 30 — refresh must refuse
    with pytest.raises(FetchError):
        country_service.refresh_countries()


def test_refresh_countries_accepts_full_list(temp_db, monkeypatch):

    rows = [wdqs_binding(f"Q{1000 + i}", f"Country {i}") for i in range(150)]
    rows.append(wdqs_binding("Q16", "Canada", "CA"))
    monkeypatch.setattr(country_service, "run_query", lambda q: rows)

    saved = country_service.refresh_countries()

    assert len(saved) == 151

    countries = country_service.get_countries(include_africa=False)
    assert {c["qid"] for c in countries} == {f"Q{1000 + i}" for i in range(150)} | {"Q16"}
    assert country_service.resolve_country("Canada")["qid"] == "Q16"


def test_refresh_countries_caches_region_membership(temp_db, monkeypatch):

    rows = [wdqs_binding(f"Q{2000 + i}", f"Country {i}") for i in range(150)]
    rows.append(wdqs_binding("Q148", "China", "CN", region="Q48"))
    rows.append(wdqs_binding("Q149", "Unmapped", region="Q999"))
    monkeypatch.setattr(country_service, "run_query", lambda q: rows)

    saved = country_service.refresh_countries()

    assert len(saved) == 152
    assert country_service.resolve_region("asia")["qid"] == "Q48"
    assert [
        country["qid"]
        for country in country_service.get_region_countries("asia")
    ] == ["Q148"]
    assert country_service.get_region_countries("europe") == []


def test_refresh_countries_replaces_stale_region_membership(temp_db, monkeypatch):

    first = [wdqs_binding(f"Q{3000 + i}", f"Country {i}") for i in range(150)]
    first.append(wdqs_binding("Q148", "China", region="Q48"))
    monkeypatch.setattr(country_service, "run_query", lambda q: first)
    country_service.refresh_countries()

    second = [wdqs_binding(f"Q{4000 + i}", f"Country {i}") for i in range(150)]
    second.append(wdqs_binding("Q183", "Germany", region="Q46"))
    monkeypatch.setattr(country_service, "run_query", lambda q: second)
    country_service.refresh_countries()

    assert country_service.get_region_countries("asia") == []
    assert [
        country["qid"]
        for country in country_service.get_region_countries("europe")
    ] == ["Q183"]


def test_refresh_countries_failure_preserves_last_good_cache(temp_db, monkeypatch):

    good = [wdqs_binding(f"Q{i}", f"Country {i}") for i in range(150)]
    monkeypatch.setattr(country_service, "run_query", lambda q: good)
    country_service.refresh_countries()

    def failing(q):
        raise FetchError("WDQS down")

    monkeypatch.setattr(country_service, "run_query", failing)

    with pytest.raises(FetchError):
        country_service.refresh_countries()

    countries = country_service.get_countries(include_africa=False)
    assert len(countries) == 150


def test_refresh_countries_empty_result_preserves_cache(temp_db, monkeypatch):

    good = [wdqs_binding(f"Q{i}", f"Country {i}") for i in range(150)]
    monkeypatch.setattr(country_service, "run_query", lambda q: good)
    country_service.refresh_countries()

    monkeypatch.setattr(country_service, "run_query", lambda q: [])

    with pytest.raises(FetchError):
        country_service.refresh_countries()

    assert len(country_service.get_countries(include_africa=False)) == 150


def test_refresh_countries_skips_malformed_rows(temp_db, monkeypatch):

    rows = [wdqs_binding(f"Q{i}", f"Country {i}") for i in range(150)]
    rows.append({"country": {"value": "http://www.wikidata.org/entity/not-a-qid"},
                "countryLabel": {"value": "Broken"}})
    rows.append(wdqs_binding("Q777", ""))
    rows.append(wdqs_binding("Q888", "Q888"))

    monkeypatch.setattr(country_service, "run_query", lambda q: rows)

    saved = country_service.refresh_countries()

    assert len(saved) == 150
    assert all(c["qid"].startswith("Q") and c["qid"][1:].isdigit() for c in saved)
    assert all(c["name"] and c["name"] != c["qid"] for c in saved)


# ================= RESOLVING COUNTRY REFERENCES =================

def test_resolve_country_by_name(temp_db):
    assert country_service.resolve_country("nigeria")["qid"] == "Q1033"


def test_resolve_country_is_case_insensitive(temp_db):
    assert country_service.resolve_country("NIGERIA")["qid"] == "Q1033"


def test_resolve_country_by_slug(temp_db):
    assert country_service.resolve_country("burkina_faso")["qid"] == "Q965"


def test_resolve_country_by_qid(temp_db):
    assert country_service.resolve_country("Q1033")["qid"] == "Q1033"
    assert country_service.resolve_country("wd:Q1033")["qid"] == "Q1033"


def test_resolve_country_africa(temp_db):
    resolved = country_service.resolve_country("africa")
    assert resolved["qid"] == "Q15"
    assert resolved["name"] == "Africa"


def test_resolve_country_unknown_returns_none(temp_db):
    assert country_service.resolve_country("atlantis") is None
    assert country_service.resolve_country("") is None
    assert country_service.resolve_country(None) is None


# ================= RESOLVING REGION REFERENCES =================

@pytest.mark.parametrize("value, qid", [
    ("asia", "Q48"),
    ("ASIA", "Q48"),
    ("north_america", "Q49"),
    ("Q46", "Q46"),
    ("wd:Q18", "Q18"),
])
def test_resolve_region_by_name_slug_or_qid(temp_db, value, qid):

    region = country_service.resolve_region(value)

    assert region["qid"] == qid
    assert region["kind"] == "region"


def test_resolve_region_unknown_returns_none(temp_db):
    assert country_service.resolve_region("atlantis") is None
    assert country_service.resolve_region("") is None
    assert country_service.resolve_region(None) is None


def test_get_region_countries_reads_cached_members_in_name_order(temp_db):

    ensure_schema()
    conn = sqlite3.connect(temp_db)
    cache_country(conn, "Q148", "China", region="Q48")
    cache_country(conn, "Q17", "Japan", region="Q48")
    cache_country(conn, "Q668", "India", region="Q48")
    conn.commit()
    conn.close()

    countries = country_service.get_region_countries("asia")

    assert [country["qid"] for country in countries] == ["Q148", "Q668", "Q17"]


def test_get_region_countries_falls_back_to_the_seed_for_africa(temp_db):

    countries = country_service.get_region_countries("africa")

    assert any(country["qid"] == "Q1033" for country in countries)
    assert len(countries) <= country_service.MAX_REGION_COUNTRIES


def test_get_region_countries_rejects_regions_above_the_query_bound(temp_db):

    ensure_schema()
    conn = sqlite3.connect(temp_db)
    members = [
        (f"Q{5000 + i}", f"Country {i:03d}", None)
        for i in range(country_service.MAX_REGION_COUNTRIES + 1)
    ]
    conn.executemany(
        "INSERT INTO countries (qid, name, iso2) VALUES (?, ?, ?)",
        members,
    )
    conn.executemany(
        "INSERT INTO country_regions (country_qid, region_qid) VALUES (?, ?)",
        [(qid, "Q48") for qid, _, _ in members],
    )
    conn.commit()
    conn.close()

    with pytest.raises(ValueError, match="more than 100 cached countries"):
        country_service.get_region_countries("asia")
