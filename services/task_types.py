"""Task copy and difficulty derived from the central property catalog."""

from services.property_catalog import implemented_properties

TASK_DEFINITIONS = {
    prop.key: {
        "message": prop.message,
        "action": prop.action,
        "property": prop.display_label,
        "difficulty": prop.difficulty,
        "hint": prop.hint,
    }
    for prop in implemented_properties()
}


def generate_task_details(task_type):
    definition = TASK_DEFINITIONS.get(task_type)

    if not definition:
        return ("Incomplete data", "Improve this item", "General")

    return (definition["message"], definition["action"], definition["property"])


def get_difficulty(task_type):
    definition = TASK_DEFINITIONS.get(task_type)
    return definition["difficulty"] if definition else "general"


def get_hint(task_type):
    definition = TASK_DEFINITIONS.get(task_type)
    return definition["hint"] if definition else None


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
