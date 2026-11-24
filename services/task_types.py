TASK_DEFINITIONS = {
    "missing_reference": {
        "message": "This item likely lacks references",
        "action": "Add a reliable source to support one of the statements",
        "property": "Reference",
        "difficulty": "intermediate",
        "hint": "Look for news articles, interviews, or databases like MusicBrainz "
                "and WorldCat. Always verify the source before citing it.",
    },
    "missing_birthdate": {
        "message": "Missing date of birth",
        "action": "Find and add a valid birth date from a reliable source",
        "property": "Date of Birth (P569)",
        "difficulty": "beginner",
        "hint": "Try the person's Wikipedia article, obituaries, interviews, "
                "or official biographies. Cite the source when you add the date.",
    },
    "missing_genre": {
        "message": "Missing music genre",
        "action": "Add the genre (e.g., Afrobeats, Hip-hop)",
        "property": "Genre (P136)",
        "difficulty": "intermediate",
        "hint": "Check album liner notes, streaming service profiles, or music "
                "journalism about the artist.",
    },
    "missing_description": {
        "message": "Missing description",
        "action": "Write a short description (e.g., 'Nigerian musician')",
        "property": "Description",
        "difficulty": "beginner",
        "hint": "A one-line summary like 'Ghanaian highlife guitarist' helps tell "
                "items apart. Base it only on verifiable facts in the item.",
    },
}


def generate_task_details(task_type):
    definition = TASK_DEFINITIONS.get(task_type)

    if not definition:
        return ("Incomplete data", "Improve this item", "General")

    return (definition["message"], definition["action"], definition["property"])


def get_difficulty(task_type):
    definition = TASK_DEFINITIONS.get(task_type)

    if not definition:
        return "general"

    return definition["difficulty"]


def get_hint(task_type):
    definition = TASK_DEFINITIONS.get(task_type)

    if not definition:
        return None

    return definition["hint"]


def build_tasks(data, country, topic, task_type, fetched_at=None):

    country_name = country["name"] if isinstance(country, dict) else country

    tasks = []

    for item in data:

        qid = item['item']['value'].split('/')[-1]
        # SPARQL no longer carries labels; validation fills them from the
        # Wikidata API. Until then the QID is a better fallback than "No label".
        label = item.get('itemLabel', {}).get('value') or qid
        item_task_type = (
            item.get("taskType", {}).get("value") if task_type == "any" else task_type
        )
        item_topic = (
            item.get("topicName", {}).get("value") if topic == "all" else topic
        )
        item_task_type = item_task_type or task_type
        item_topic = item_topic or topic

        message, action, property_name = generate_task_details(item_task_type)
        difficulty = get_difficulty(item_task_type)
        hint = get_hint(item_task_type)

        tasks.append({
            "qid": qid,
            "label": label,
            "country": country_name,
            "topic": item_topic,
            "taskType": item_task_type,
            "message": message,
            "action": action,
            "property": property_name,
            "wikidataUrl": item['item']['value'],
            "difficulty": difficulty,
            "hint": hint,
            "fetchedAt": fetched_at,
        })

    return tasks
