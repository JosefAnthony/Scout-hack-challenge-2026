"""Build bounded WDQS queries from the central property catalog.

All topic patterns and gap filters come from ``services.property_catalog``.
There are no per-property query branches: adding a PropertyDef with an
implemented rule is enough to make a new missing-property task discoverable.
"""

from services.country_service import (
    AFRICA,
    get_region_countries,
    resolve_country,
    resolve_region,
)
from services.property_catalog import (
    MAX_QUERY_LIMIT,
    QUERY_LIMIT,
    TOPICS as TOPIC_DEFINITIONS,
    applicable_properties,
    applicable_topics,
    gap_sparql,
    get_property,
    get_topic,
    implemented_properties,
    is_property_implemented,
    property_applies_to_topic,
)

# Backwards-compatible views used by existing callers. They are derived, never
# maintained by hand.
TOPICS = {
    key: {
        "occupation": definition.occupation,
        "extra": definition.extra_sparql or None,
    }
    for key, definition in TOPIC_DEFINITIONS.items()
}

TASK_TYPE_FILTERS = {
    prop.key: gap_sparql(prop.key)
    for prop in implemented_properties()
}

# Each SPARQL query returns at most one batch. OFFSET is used only by the
# background discovery job; interactive requests read the local task pool.
# The batch size and its hard cap live in ``services.property_catalog`` so the
# API and SPARQL builder share one validated configuration value.

# Very large occupations (for example association football players) time out on
# WDQS when the gap filter is applied to the whole class. A bounded candidate
# subquery keeps the scan cheap; the outer query still returns at most 20 gaps.
# The candidate window is 100 batches wide, so a gap-space OFFSET of 20 maps to
# a candidate OFFSET of 2000.
CANDIDATE_WINDOW = 2000
CANDIDATES_PER_GAP_BATCH = CANDIDATE_WINDOW // QUERY_LIMIT


def _offset_clause(offset):
    return f"\nOFFSET {offset}" if offset else ""


def supports_all_countries():
    return True


def _country_clause_for(resolved_country):
    if resolved_country["qid"] == "ALL":
        return ""
    region = resolve_region(resolved_country["qid"])
    if region and region["qid"] == AFRICA["qid"]:
        return (
            "  ?item wdt:P27 ?ctry.\n"
            "  ?ctry wdt:P30 wd:Q15."
        )
    if region:
        members = get_region_countries(region["qid"])
        if not members:
            raise ValueError(
                f"No cached country membership is available for {region['name']}. "
                "Refresh the country cache and try again."
            )
        member_qids = " ".join(f"wd:{country['qid']}" for country in members)
        return (
            f"  VALUES ?ctry {{ {member_qids} }}\n"
            "  ?item wdt:P27 ?ctry."
        )
    return f"  ?item wdt:P27 wd:{resolved_country['qid']}."


def _topic_patterns(topic):
    return tuple(f"  {pattern}" for pattern in TOPIC_DEFINITIONS[topic].patterns)


def _candidate_query(country_clause, patterns, topic_name=None,
                     limit=QUERY_LIMIT, offset=0):
    """Select a bounded batch of items, optionally tagging their topic."""
    select_vars = "?item ?topicName" if topic_name else "?item"
    lines = []
    if country_clause:
        lines.append(country_clause)
    lines.extend(patterns)
    if topic_name:
        lines.append(f'  BIND("{topic_name}" AS ?topicName)')
    body = "\n".join(lines)

    return f"""{{
  SELECT {select_vars} WHERE {{
{body}
  }}
  ORDER BY ?item
  LIMIT {limit}{_offset_clause(offset)}
}}"""


def _all_topics_pattern():
    """Topic union derived from topic applicability metadata."""
    value_topics = [
        definition for definition in TOPIC_DEFINITIONS.values()
        if not definition.extra_patterns
    ]
    custom_topics = [
        definition for definition in TOPIC_DEFINITIONS.values()
        if definition.extra_patterns
    ]

    topic_values = "\n".join(
        f'      ({definition.occupation} "{definition.key}")'
        for definition in value_topics
    )
    branches = [f"""    {{
      ?item wdt:P106 ?occupation.
      VALUES (?occupation ?topicName) {{
{topic_values}
      }}
    }}"""]

    for definition in custom_topics:
        patterns = "\n".join(
            f"      {pattern}" for pattern in definition.patterns
        )
        branches.append(f"""    {{
{patterns}
      BIND("{definition.key}" AS ?topicName)
    }}""")

    return "{\n" + "\n    UNION\n".join(branches) + "\n  }"


def _topic_guard(task_type):
    """Restrict an all-topics query to the topics where a property applies."""
    prop = get_property(task_type)
    if not prop or prop.topics is None:
        return ""

    allowed = applicable_topics(task_type)
    if not allowed or len(allowed) == len(TOPIC_DEFINITIONS):
        return ""

    if len(allowed) == 1:
        return f'FILTER(?topicName = "{allowed[0]}")\n  '

    values = ", ".join(f'"{topic}"' for topic in allowed)
    return f"FILTER(?topicName IN ({values}))\n  "


def _indent(text, spaces):
    pad = " " * spaces
    return text.replace("\n", "\n" + pad)


def _any_bind(properties, guarded, language=None):
    """Build the nested IF expression that assigns an `any` task type."""
    def expression(index, indent):
        if index >= len(properties):
            return '""'

        prop = properties[index]
        condition = prop.generation.sparql_condition(language)

        if guarded and prop.topics is not None:
            allowed = applicable_topics(prop.key)
            if len(allowed) == 1:
                guard = f'?topicName = "{allowed[0]}"'
            else:
                values = ", ".join(f'"{topic}"' for topic in allowed)
                guard = f"?topicName IN ({values})"
            condition = f"{guard} && {condition}"

        condition = _indent(condition, indent + 4)
        following = expression(index + 1, indent + 2)
        return (
            f'IF({condition}, "{prop.key}",\n'
            f'{" " * indent}{following})'
        )

    return f"  BIND(\n    {expression(0, 4)} AS ?taskType\n  )"


def build_query(country, topic, task_type, limit=QUERY_LIMIT, offset=0,
                language=None):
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

    if not all_topics and not get_topic(topic):
        raise ValueError(
            f"Unknown topic: '{topic}'. Supported: {', '.join(sorted(TOPICS))}"
        )

    if not any_task_type:
        prop = get_property(task_type)
        if not prop:
            raise ValueError(
                f"Unknown task type: '{task_type}'. "
                f"Supported: {', '.join(sorted(TASK_TYPE_FILTERS))}"
            )
        if not is_property_implemented(task_type):
            raise ValueError(
                f"Task type '{task_type}' is registered but not implemented yet."
            )
        if not property_applies_to_topic(task_type, topic):
            raise ValueError(
                f"Task type '{task_type}' does not apply to topic '{topic}'."
            )

    resolved = resolve_country(country)
    if not resolved:
        raise ValueError(
            f"Unknown country or region: '{country}'. Use 'all', a country "
            "name or QID (e.g. 'nigeria', 'Q1033'), or a cached region name "
            "such as 'africa' or 'asia'."
        )

    country_clause = _country_clause_for(resolved)
    paging = f"ORDER BY ?item\nLIMIT {limit}{_offset_clause(offset)}"

    if any_task_type:
        if all_topics:
            branches = [
                _candidate_query(
                    country_clause, _topic_patterns(key), key, limit, offset
                )
                for key in TOPIC_DEFINITIONS
            ]
        else:
            branches = [_candidate_query(
                country_clause, _topic_patterns(topic), topic, limit, offset
            )]

        candidates = "\nUNION\n".join(branches)
        task_bind = _any_bind(
            applicable_properties(topic), guarded=all_topics, language=language
        )

        return f"""SELECT ?item ?topicName ?taskType WHERE {{
  {{
    SELECT ?item ?topicName WHERE {{
{candidates}
    }}
  }}
{task_bind}
  FILTER(?taskType != "")
}}
{paging}"""

    if all_topics:
        return f"""SELECT ?item ?topicName ?taskType WHERE {{
  {country_clause}
  {_all_topics_pattern()}
  {{
            {gap_sparql(task_type, language)}
    {_topic_guard(task_type)}BIND("{task_type}" AS ?taskType)
  }}
}}
{paging}"""

    candidate_offset = offset * CANDIDATES_PER_GAP_BATCH
    candidates = _candidate_query(
        country_clause,
        _topic_patterns(topic),
        limit=CANDIDATE_WINDOW,
        offset=candidate_offset,
    )

    return f"""SELECT ?item ?topicName ?taskType WHERE {{
  {candidates}
  hint:Prior hint:runFirst true.
        {gap_sparql(task_type, language)}
  BIND("{topic}" AS ?topicName)
  BIND("{task_type}" AS ?taskType)
}}
{paging}"""
