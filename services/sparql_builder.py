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

    topic = topic.lower() if topic else ""
    all_topics = topic == "all"
    any_task_type = task_type == "any"
    topic_wd = TOPICS.get(topic)

    if not topic_wd and not all_topics:
        raise ValueError(
            f"Unknown topic: '{topic}'. Supported: {', '.join(sorted(TOPICS))}"
        )

    missing_filter = TASK_TYPE_FILTERS.get(task_type)

    if not missing_filter and not any_task_type:
        raise ValueError(
            f"Unknown task type: '{task_type}'. "
            f"Supported: {', '.join(sorted(TASK_TYPE_FILTERS))}"
        )

    resolved = resolve_country(country)

    if not resolved:
        raise ValueError(
            f"Unknown country: '{country}'. Use 'all', a country name or QID "
            f"(e.g. 'nigeria', 'Q1033'), or 'africa' for the whole continent"
        )

    def country_clause_for(resolved_country):
        if resolved_country["qid"] == "ALL":
            return ""
        if resolved_country["qid"] == "Q15":
            return """
  ?item wdt:P27 ?ctry.
  ?ctry wdt:P30 wd:Q15."""
        return f"""
  ?item wdt:P27 wd:{resolved_country['qid']}."""

    if all_topics or any_task_type:
        query_topics = list(TOPICS) if all_topics else [topic]
        topic_values = "\n".join(
            f'    ({TOPICS[name]["occupation"]} "{name}")'
            for name in query_topics
        )
        query_types = list(TASK_TYPE_FILTERS) if any_task_type else [task_type]
        branches = []
        for query_type in query_types:
            if query_type == "missing_genre":
                topic_guard = 'FILTER(?topicName = "musicians")\n  '
            else:
                topic_guard = ""
            branches.append(f"""{{
{TASK_TYPE_FILTERS[query_type]}
  {topic_guard}BIND(\"{query_type}\" AS ?taskType)
}}""")

        unions = "\n  UNION\n".join(branches)
        country_clause = country_clause_for(resolved)
        return f"""SELECT ?item ?itemLabel ?topicName ?taskType WHERE {{
{country_clause}
  ?item wdt:P106 ?occupation.
  VALUES (?occupation ?topicName) {{
{topic_values}
  }}
  FILTER(?topicName != "women_scientists" || EXISTS {{ ?item wdt:P21 wd:Q6581097. }})
  {{
    {unions}
  }}
  SERVICE wikibase:label {{
    bd:serviceParam wikibase:language "en".
  }}
}}
LIMIT {QUERY_LIMIT}"""

    country_clause = country_clause_for(resolved)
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
