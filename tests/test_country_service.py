import sqlite3

import pytest

from services import country_service
from utils.fetcher import FetchError


def wdqs_binding(qid, label, code=None):
    row = {"country": {"value": f"http://www.wikidata.org/entity/{qid}"},
           "countryLabel": {"value": label}}
    if code:
        row["code"] = {"value": code}
    return row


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
