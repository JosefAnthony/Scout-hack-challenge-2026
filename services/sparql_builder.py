def build_query(country, topic, task_type):

    country_map = {
        "nigeria": "wd:Q1033",
        "ghana": "wd:Q117",
        "kenya": "wd:Q114"
    }

    topic_map = {
        "musicians": "wd:Q639669",
        "writers": "wd:Q36180",
        "politicians": "wd:Q82955",
        "actors": "wd:Q33999"
    }

    country_wd = country_map.get(country.lower())
    topic_wd = topic_map.get(topic.lower())

    if not country_wd or not topic_wd:
        return ""

    # VERY LIGHT QUERY
    return f"""
    SELECT ?item ?itemLabel WHERE {{
      ?item wdt:P27 {country_wd}.
      ?item wdt:P106 {topic_wd}.

      SERVICE wikibase:label {{
        bd:serviceParam wikibase:language "en".
      }}
    }}
    LIMIT 5
    """