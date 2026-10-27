from services.country_service import resolve_country

TOPICS = {
    "musicians": {
        "occupation": "wd:Q639669",
        "extra": None,
    },
    "writers": {
        "occupation": "wd:Q36180",
        "extra": None,
    },
    "politicians": {
        "occupation": "wd:Q82955",
        "extra": None,
    },
    "actors": {
        "occupation": "wd:Q33999",
        "extra": None,
    },
    "scientists": {
        "occupation": "wd:Q901",
        "extra": None,
    },
    "women_scientists": {
        "occupation": "wd:Q901",
        "extra": "  ?item wdt:P21 wd:Q6581097."
    },
}

TASK_TYPE_FILTERS = {
    "missing_birthdate": """
  MINUS { ?item wdt:P569 ?birthDate. }""",
    "missing_genre": """
  MINUS { ?item wdt:P136 ?genre. }""",
    "missing_description": """
  OPTIONAL {
    ?item schema:description ?itemDescription.
    FILTER(LANG(?itemDescription) = "en")
  }
  FILTER(!BOUND(?itemDescription))""",
    "missing_reference": """
  ?item p:P27 ?citizenshipStatement.
  FILTER NOT EXISTS { ?citizenshipStatement prov:wasDerivedFrom ?ref. }""",
}

QUERY_LIMIT = 20


def build_query(country, topic, task_type):

    topic_wd = TOPICS.get(topic.lower() if topic else "")

    if not topic_wd:
        raise ValueError(
            f"Unknown topic: '{topic}'. Supported: {', '.join(sorted(TOPICS))}"
        )

    missing_filter = TASK_TYPE_FILTERS.get(task_type)

    if not missing_filter:
        raise ValueError(
            f"Unknown task type: '{task_type}'. "
            f"Supported: {', '.join(sorted(TASK_TYPE_FILTERS))}"
        )

    resolved = resolve_country(country)

    if not resolved:
        raise ValueError(
            f"Unknown country: '{country}'. Use an African country name or QID "
            f"(e.g. 'nigeria', 'Q1033'), or 'africa' for the whole continent"
        )

    if resolved["qid"] == "Q15":
        country_clause = """
  ?item wdt:P27 ?ctry.
  ?ctry wdt:P30 wd:Q15."""
    else:
        country_clause = f"""
  ?item wdt:P27 wd:{resolved['qid']}."""

    extra_clause = topic_wd["extra"] or ""

    return f"""SELECT ?item ?itemLabel WHERE {{
{country_clause}
  ?item wdt:P106 {topic_wd['occupation']}.{extra_clause}
{missing_filter}

  SERVICE wikibase:label {{
    bd:serviceParam wikibase:language "en".
  }}
}}
LIMIT {QUERY_LIMIT}"""
