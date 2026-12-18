"""Task copy and difficulty derived from the central property catalog."""

from collections.abc import Mapping, Sequence
from typing import Any, Optional, TypedDict, Union

from services.property_catalog import (
    RULE_MISSING_DESCRIPTION,
    gap_language,
    get_property,
    implemented_properties,
)


class TaskDefinition(TypedDict):
    message: str
    action: str
    property: str
    difficulty: str
    hint: Optional[str]
    language: Optional[str]


class GeneratedTask(TypedDict):
    qid: str
    label: str
    labelLanguage: Optional[str]
    country: str
    topic: str
    taskType: str
    gapLanguage: Optional[str]
    message: str
    action: str
    property: str
    wikidataUrl: str
    difficulty: str
    hint: Optional[str]
    language: Optional[str]
    fetchedAt: Optional[str]


TASK_DEFINITIONS: dict[str, TaskDefinition] = {
    prop.key: {
        "message": prop.message,
        "action": prop.action,
        "property": prop.display_label,
        "difficulty": prop.difficulty,
        "hint": prop.hint,
        "language": (
            prop.generation.language
            if prop.generation.kind == RULE_MISSING_DESCRIPTION
            else None
        ),
    }
    for prop in implemented_properties()
}


def generate_task_details(task_type: str) -> tuple[str, str, str]:
    definition = TASK_DEFINITIONS.get(task_type)

    if not definition:
        return ("Incomplete data", "Improve this item", "General")

    return (definition["message"], definition["action"], definition["property"])


def get_difficulty(task_type: str) -> str:
    definition = TASK_DEFINITIONS.get(task_type)
    return definition["difficulty"] if definition else "general"


def get_hint(task_type: str) -> Optional[str]:
    definition = TASK_DEFINITIONS.get(task_type)
    return definition["hint"] if definition else None


def get_language(
    task_type: str, language: Optional[str] = None
) -> Optional[str]:
    """Return the exact target language code for description tasks."""
    definition = get_property(task_type)
    if (
        not definition
        or definition.generation.kind != RULE_MISSING_DESCRIPTION
    ):
        return None
    return (
        definition.generation.language
        or gap_language(task_type, language)
        or None
    )


def build_tasks(
    data: Sequence[Mapping[str, Any]],
    country: Union[str, Mapping[str, str]],
    topic: str,
    task_type: str,
    fetched_at: Optional[str] = None,
    language: Optional[str] = None,
) -> list[GeneratedTask]:
    country_name = country if isinstance(country, str) else country["name"]

    tasks: list[GeneratedTask] = []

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
        task_language = get_language(item_task_type, language)

        tasks.append({
            "qid": qid,
            "label": label,
            "labelLanguage": None,  # set when the label is hydrated
            "country": country_name,
            "topic": item_topic,
            "taskType": item_task_type,
            "gapLanguage": gap_language(item_task_type, language),
            "message": message,
            "action": action,
            "property": property_name,
            "wikidataUrl": item['item']['value'],
            "difficulty": difficulty,
            "hint": hint,
            "language": task_language,
            "fetchedAt": fetched_at,
        })

    return tasks
