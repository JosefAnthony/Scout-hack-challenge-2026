"""Edit summaries for Wikidata changes submitted through Scout's inline editor.

Summaries are built only from fixed task-type metadata (property names and
IDs) and validated language codes. Free-text values typed by users, such as
task labels, guidance, hints or statement IDs, are never included.
"""

import re
from typing import Any, Mapping, Optional

# MediaWiki stores edit summaries of at most 500 characters.
MAX_EDIT_SUMMARY_LENGTH = 500
SCOUT_ATTRIBUTION = "via Scout"

LANGUAGE_CODE_PATTERN = re.compile(r"^[a-z]{2,3}(?:-[a-z0-9]{1,8})*$")

_SUMMARY_TEMPLATES: dict[str, str] = {
    "missing_birthdate": "Added date of birth (P569)",
    "missing_genre": "Added genre (P136)",
    "missing_description": "Added description",
    "missing_reference": "Added a reference",
    "missing_official_website": "Added official website (P856)",
    "missing_place_of_birth": "Added place of birth (P19)",
}

SUPPORTED_SUMMARY_TASK_TYPES = frozenset(_SUMMARY_TEMPLATES)


def _language_code(changes: Optional[Mapping[str, Any]]) -> Optional[str]:
    if not changes:
        return None
    value = changes.get("language")
    if not isinstance(value, str):
        return None
    code = value.strip().lower()
    return code if LANGUAGE_CODE_PATTERN.fullmatch(code) else None


def enforce_summary_length(
    summary: str, max_length: int = MAX_EDIT_SUMMARY_LENGTH
) -> str:
    """Trim a summary to the Wikidata limit, keeping the Scout attribution."""
    summary = " ".join(summary.split())
    if len(summary) <= max_length:
        return summary
    suffix = f" {SCOUT_ATTRIBUTION}"
    if summary.endswith(suffix):
        body = summary[: -len(suffix)]
        room = max_length - len(suffix) - 1
        return body[:room].rstrip() + "…" + suffix
    return summary[: max_length - 1].rstrip() + "…"


def build_edit_summary(
    task_type: str, changes: Optional[Mapping[str, Any]] = None
) -> str:
    """Return the edit summary for a supported inline-editor task type."""
    template = _SUMMARY_TEMPLATES.get(task_type)
    if template is None:
        raise ValueError(f"No edit summary is defined for task type '{task_type}'.")
    summary = template
    if task_type == "missing_description":
        language = _language_code(changes)
        if language:
            summary = f"{summary} ({language})"
    return enforce_summary_length(f"{summary} {SCOUT_ATTRIBUTION}")
