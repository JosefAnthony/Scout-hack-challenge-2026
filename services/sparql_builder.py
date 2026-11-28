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
        "extra": "  ?item wdt:P21 wd:Q6581097.",
    },
    "footballers": {
        "occupation": "wd:Q937857",  # association football player
        "extra": None,
    },
}

# FILTER NOT EXISTS is substantially cheaper than MINUS on WDQS/Blazegraph and
# lets us keep the projection to item/topic/task type. Labels are fetched in a
# single batched wbgetentities call instead of SERVICE wikibase:label.
TASK_TYPE_FILTERS = {
    "missing_birthdate": (
        'FILTER NOT EXISTS { ?item wdt:P569 ?birthDate. }'
    ),
    "missing_genre": (
        'FILTER NOT EXISTS { ?item wdt:P136 ?genre. }'
    ),
    "missing_description": (
        'FILTER NOT EXISTS {\n'
        '    ?item schema:description ?itemDescription.\n'
        '    FILTER(LANG(?itemDescription) = "en")\n'
        '  }'
    ),
    "missing_reference": (
        '?item p:P27 ?citizenshipStatement.\n'
        '  FILTER NOT EXISTS { ?citizenshipStatement prov:wasDerivedFrom ?ref. }'
    ),
}

# Each SPARQL query returns at most one batch. OFFSET is used only by the
# background discovery job; interactive requests read the local task pool.
QUERY_LIMIT = 20
MAX_QUERY_LIMIT = 20

# Very large occupations (for example association football players) time out on
# WDQS when the gap filter is applied to the whole class. A bounded candidate
# subquery keeps the scan cheap; the outer query still returns at most 20 gaps.
# The candidate window is 100 batches wide, so a gap-space OFFSET of 20 maps to
# a candidate OFFSET of 2000.
CANDIDATE_WINDOW = 2000
CANDIDATES_PER_GAP_BATCH = CANDIDATE_WINDOW // QUERY_LIMIT


def _offset_clause(offset):
    return f"\nOFFSET {offset}" if offset else ""


def build_query(country, topic, task_type, limit=QUERY_LIMIT, offset=0):

    try:
        limit = int(limit)
    except (TypeError, ValueError):
        raise ValueError("limit must be an integer")

    try:
        offset = int(offset)
    except (TypeError, ValueError):
        raise ValueError("offset must be an integer")

    if limit < 1 or limit > MAX_QUERY_LIMIT:
        raise ValueError(f"limit must be between 1 and {MAX_QUERY_LIMIT}")

    if offset < 0:
        raise ValueError("offset must be 0 or greater")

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

    paging = f"ORDER BY ?item\nLIMIT {limit}{_offset_clause(offset)}"
    country_clause = country_clause_for(resolved)

    if any_task_type:
        if all_topics:
            candidate_branches = []
            for candidate_topic, definition in TOPICS.items():
                extra_clause = definition["extra"] or ""
                if candidate_topic == "women_scientists":
                    extra_clause = "  ?item wdt:P21 wd:Q6581097."
                country_clause = country_clause_for(resolved)
                candidate_branches.append(f"""{{
  SELECT ?item WHERE {{
{country_clause}
    ?item wdt:P106 {definition['occupation']}.{extra_clause}
  }}
  ORDER BY ?item
  LIMIT {limit}{_offset_clause(offset)}
}}""")
            candidates = "\nUNION\n".join(candidate_branches)
        else:
            topic_definition = TOPICS[topic]
            extra_clause = topic_definition["extra"] or ""
            country_clause = country_clause_for(resolved)
            candidates = f"""{{
  SELECT ?item WHERE {{
{country_clause}
    ?item wdt:P106 {topic_definition['occupation']}.{extra_clause}
  }}
  ORDER BY ?item
  LIMIT {limit}{_offset_clause(offset)}
}}"""
        return f"""SELECT ?item ?topicName ?taskType WHERE {{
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
}}
{paging}"""

    if all_topics:
        topic_pattern = topic_pattern_for()
        topic_guard = (
            'FILTER(?topicName = "musicians")\n  '
            if task_type == "missing_genre"
            else ""
        )
        return f"""SELECT ?item ?topicName ?taskType WHERE {{
  {country_clause}
  {topic_pattern}
  {{
    {missing_filter}
    {topic_guard}BIND("{task_type}" AS ?taskType)
  }}
}}
{paging}"""

    country_clause = country_clause_for(resolved)
    extra_clause = topic_wd["extra"] or ""
    candidate_offset = offset * CANDIDATES_PER_GAP_BATCH

    return f"""SELECT ?item ?topicName ?taskType WHERE {{
  {{
    SELECT ?item WHERE {{
{country_clause}
      ?item wdt:P106 {topic_wd['occupation']}.{extra_clause}
    }}
    ORDER BY ?item
    LIMIT {CANDIDATE_WINDOW}{_offset_clause(candidate_offset)}
  }}
  hint:Prior hint:runFirst true.
  {missing_filter}
  BIND("{topic}" AS ?topicName)
  BIND("{task_type}" AS ?taskType)
}}
{paging}"""
