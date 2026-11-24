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

QUERY_LIMIT = 100
MAX_QUERY_LIMIT = 100


def build_query(country, topic, task_type, limit=QUERY_LIMIT):

    try:
        limit = int(limit)
    except (TypeError, ValueError):
        raise ValueError("limit must be an integer")

    if limit < 1 or limit > MAX_QUERY_LIMIT:
        raise ValueError(f"limit must be between 1 and {MAX_QUERY_LIMIT}")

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

    def topic_pattern_for():
        if not all_topics:
            topic_definition = TOPICS[topic]
            extra_clause = topic_definition["extra"] or ""
            return f"""?item wdt:P106 {topic_definition['occupation']}.{extra_clause}
  BIND("{topic}" AS ?topicName)"""

        standard_topics = [name for name in TOPICS if name != "women_scientists"]
        topic_values = "\n".join(
            f'      ({TOPICS[name]["occupation"]} "{name}")'
            for name in standard_topics
        )
        return f"""{{
    {{
      ?item wdt:P106 ?occupation.
      VALUES (?occupation ?topicName) {{
{topic_values}
      }}
    }}
    UNION
    {{
      ?item wdt:P106 wd:Q901.
      ?item wdt:P21 wd:Q6581097.
      BIND("women_scientists" AS ?topicName)
    }}
  }}"""

    if any_task_type:
        if all_topics:
            candidate_branches = []
            for candidate_topic, definition in TOPICS.items():
                extra_clause = definition["extra"] or ""
                if candidate_topic == "women_scientists":
                    extra_clause = "  ?item wdt:P21 wd:Q6581097."
                country_clause = country_clause_for(resolved)
                candidate_branches.append(f"""{{
  SELECT ?item ("{candidate_topic}" AS ?topicName) WHERE {{
{country_clause}
    ?item wdt:P106 {definition['occupation']}.{extra_clause}
  }}
  LIMIT 100
}}""")
            candidates = "\nUNION\n".join(candidate_branches)
        else:
            topic_definition = TOPICS[topic]
            extra_clause = topic_definition["extra"] or ""
            country_clause = country_clause_for(resolved)
            candidates = f"""{{
  SELECT ?item ("{topic}" AS ?topicName) WHERE {{
{country_clause}
    ?item wdt:P106 {topic_definition['occupation']}.{extra_clause}
  }}
  LIMIT 200
}}"""
        return f"""SELECT ?item ?itemLabel ?topicName ?taskType WHERE {{
  {{
    SELECT ?item ?topicName WHERE {{
{candidates}
    }}
  }}
  BIND(
    IF(NOT EXISTS {{ ?item wdt:P569 ?birthDate. }}, "missing_birthdate",
      IF(?topicName = "musicians" && NOT EXISTS {{ ?item wdt:P136 ?genre. }}, "missing_genre",
        IF(NOT EXISTS {{
          ?item schema:description ?itemDescription.
          FILTER(LANG(?itemDescription) = "en")
        }}, "missing_description",
          IF(EXISTS {{
            ?item p:P27 ?citizenshipStatement.
            FILTER NOT EXISTS {{ ?citizenshipStatement prov:wasDerivedFrom ?ref. }}
          }}, "missing_reference", "")
        )
      )
    ) AS ?taskType
  )
  FILTER(?taskType != "")
  SERVICE wikibase:label {{
    bd:serviceParam wikibase:language "en".
  }}
}}
LIMIT {limit}"""

    if all_topics:
        topic_pattern = topic_pattern_for()
        query_types = [task_type]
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
  {{
    SELECT ?item ?topicName ?taskType WHERE {{
{country_clause}
  {topic_pattern}
  {{
    {unions}
  }}
    }}
    LIMIT {limit}
  }}
  SERVICE wikibase:label {{
    bd:serviceParam wikibase:language "en".
  }}
}}"""

    country_clause = country_clause_for(resolved)
    extra_clause = topic_wd["extra"] or ""

    return f"""SELECT ?item ?itemLabel WHERE {{
  {{
    SELECT ?item WHERE {{
{country_clause}
  ?item wdt:P106 {topic_wd['occupation']}.{extra_clause}
{missing_filter}
    }}
    LIMIT {limit}
  }}
  SERVICE wikibase:label {{
    bd:serviceParam wikibase:language "en".
  }}
}}"""
