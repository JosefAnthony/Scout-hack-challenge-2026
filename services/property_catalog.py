"""Central configuration for Scout topics and Wikidata gap properties.

This module is the single source of truth for:

* topics (the Wikidata classes Scout discovers),
* properties (including their IDs, copy, difficulty and applicability), and
* task-generation rules (how a gap is found in WDQS and validated).

Task IDs are deliberately stable: they are used as database keys, combo keys and
campaign definitions. Adding a property should only require a new ``PropertyDef``
here; query building, validation and UI metadata are derived from it. Only
properties with implemented generation and validation rules are exposed to
selectors, discovery and the dynamic "Any missing property" filter.
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass
from typing import Any, Iterable, Optional

logger = logging.getLogger(__name__)

CATALOG_VERSION = 1

CATEGORY_CLAIM = "claim"
CATEGORY_DESCRIPTION = "description"
CATEGORY_REFERENCE = "reference"

RULE_MISSING_CLAIM = "missing_claim"
RULE_MISSING_DESCRIPTION = "missing_description"
RULE_MISSING_REFERENCE = "missing_reference"

# Only these rules have both a WDQS generator and a wbgetentities validator.
# A PropertyDef with any other kind is registered but not discoverable.
IMPLEMENTED_RULE_KINDS = frozenset({
    RULE_MISSING_CLAIM,
    RULE_MISSING_DESCRIPTION,
    RULE_MISSING_REFERENCE,
})

ALL_TOPICS = "*"


@dataclass(frozen=True)
class TopicDef:
    """A Wikidata class that Scout can discover people from."""

    key: str
    label: str
    description: str
    entity_types: tuple[str, ...]
    occupation_qid: str
    extra_patterns: tuple[str, ...] = ()

    @property
    def occupation(self) -> str:
        return f"wd:{self.occupation_qid}"

    @property
    def extra_sparql(self) -> str:
        """Legacy one-line SPARQL suffix used by compatibility shims."""
        return "".join(f"  {pattern}" for pattern in self.extra_patterns)

    @property
    def patterns(self) -> tuple[str, ...]:
        """Complete SPARQL patterns that select items in this topic."""
        return (f"?item wdt:P106 {self.occupation}.",) + self.extra_patterns


@dataclass(frozen=True)
class GenerationRule:
    """Declarative description of a gap and how to detect it.

    WDQS and wbgetentities both consume this rule, so a new property does not
    need a separate query branch or validation branch.
    """

    kind: str
    property_id: Optional[str] = None
    language: str = "en"
    value_variable: str = "gapValue"
    statement_variable: str = "statement"

    def is_implemented(self) -> bool:
        """Return whether generation and validation are both available."""
        if self.kind not in IMPLEMENTED_RULE_KINDS:
            return False
        if self.kind in (RULE_MISSING_CLAIM, RULE_MISSING_REFERENCE):
            return bool(self.property_id)
        return bool(self.language)

    def sparql_gap(self) -> str:
        """Return the SPARQL used for a specific missing-property query."""
        if self.kind == RULE_MISSING_CLAIM:
            if not self.property_id:
                raise ValueError("missing_claim rules need a property_id")
            return (
                "FILTER NOT EXISTS { ?item wdt:"
                f"{self.property_id} ?{self.value_variable}. }}"
            )

        if self.kind == RULE_MISSING_DESCRIPTION:
            return (
                "FILTER NOT EXISTS {\n"
                "    ?item schema:description ?itemDescription.\n"
                f'    FILTER(LANG(?itemDescription) = "{self.language}")\n'
                "  }"
            )

        if self.kind == RULE_MISSING_REFERENCE:
            if not self.property_id:
                raise ValueError("missing_reference rules need a property_id")
            statement = self.statement_variable
            return (
                f"?item p:{self.property_id} ?{statement}.\n"
                f"  FILTER NOT EXISTS {{ ?{statement} prov:wasDerivedFrom ?ref. }}"
            )

        raise ValueError(f"Unknown generation rule: {self.kind}")

    def sparql_condition(self) -> str:
        """Return a boolean expression for `any` task-type assignment."""
        if self.kind == RULE_MISSING_CLAIM:
            if not self.property_id:
                raise ValueError("missing_claim rules need a property_id")
            return (
                f"NOT EXISTS {{ ?item wdt:{self.property_id} "
                f"?{self.value_variable}. }}"
            )

        if self.kind == RULE_MISSING_DESCRIPTION:
            return (
                "NOT EXISTS {\n"
                "  ?item schema:description ?itemDescription.\n"
                f'  FILTER(LANG(?itemDescription) = "{self.language}")\n'
                "}"
            )

        if self.kind == RULE_MISSING_REFERENCE:
            if not self.property_id:
                raise ValueError("missing_reference rules need a property_id")
            statement = self.statement_variable
            return (
                "EXISTS {\n"
                f"  ?item p:{self.property_id} ?{statement}.\n"
                f"  FILTER NOT EXISTS {{ ?{statement} prov:wasDerivedFrom ?ref. }}\n"
                "}"
            )

        raise ValueError(f"Unknown generation rule: {self.kind}")

    def is_gap_open(self, entity: dict[str, Any]) -> bool:
        """Validate the cached task against a wbgetentities response."""
        claims = entity.get("claims", {}) or {}

        if self.kind == RULE_MISSING_CLAIM:
            return not claims.get(self.property_id or "")

        if self.kind == RULE_MISSING_DESCRIPTION:
            descriptions = entity.get("descriptions", {}) or {}
            return not descriptions.get(self.language)

        if self.kind == RULE_MISSING_REFERENCE:
            statements = claims.get(self.property_id or "", []) or []
            return any(not statement.get("references") for statement in statements)

        # Unknown rules are kept so stale cache rows are not silently dropped.
        return True


@dataclass(frozen=True)
class PropertyDef:
    """A configurable missing-property task."""

    key: str
    label: str
    description: str
    category: str
    property_id: Optional[str]
    display_label: str
    message: str
    action: str
    difficulty: str
    hint: str
    entity_types: tuple[str, ...]
    topics: Optional[tuple[str, ...]]
    sort_order: int
    generation: GenerationRule


ENTITY_TYPES = {
    "person": {
        "label": "Person",
        "description": "A Wikidata item representing a human being (Q5).",
        "wikidata_class": "wd:Q5",
    },
}


TOPICS: dict[str, TopicDef] = {
    "musicians": TopicDef(
        key="musicians",
        label="Musicians",
        description="People whose occupation is musician (Q639669).",
        entity_types=("person",),
        occupation_qid="Q639669",
    ),
    "writers": TopicDef(
        key="writers",
        label="Writers",
        description="People whose occupation is writer (Q36180).",
        entity_types=("person",),
        occupation_qid="Q36180",
    ),
    "politicians": TopicDef(
        key="politicians",
        label="Politicians",
        description="People whose occupation is politician (Q82955).",
        entity_types=("person",),
        occupation_qid="Q82955",
    ),
    "actors": TopicDef(
        key="actors",
        label="Actors",
        description="People whose occupation is actor (Q33999).",
        entity_types=("person",),
        occupation_qid="Q33999",
    ),
    "scientists": TopicDef(
        key="scientists",
        label="Scientists",
        description="People whose occupation is scientist (Q901).",
        entity_types=("person",),
        occupation_qid="Q901",
    ),
    "women_scientists": TopicDef(
        key="women_scientists",
        label="Women scientists",
        description="Female people whose occupation is scientist (Q901).",
        entity_types=("person",),
        occupation_qid="Q901",
        extra_patterns=("?item wdt:P21 wd:Q6581097.",),
    ),
    "footballers": TopicDef(
        key="footballers",
        label="Footballers",
        description="People whose occupation is association football player (Q937857).",
        entity_types=("person",),
        occupation_qid="Q937857",
    ),
}


PROPERTIES: dict[str, PropertyDef] = {
    "missing_birthdate": PropertyDef(
        key="missing_birthdate",
        label="Date of birth",
        description="The person's date of birth (P569).",
        category=CATEGORY_CLAIM,
        property_id="P569",
        display_label="Date of Birth (P569)",
        message="Missing date of birth",
        action="Find and add a valid birth date from a reliable source",
        difficulty="beginner",
        hint=(
            "Try the person's Wikipedia article, obituaries, interviews, "
            "or official biographies. Cite the source when you add the date."
        ),
        entity_types=("person",),
        topics=None,
        sort_order=10,
        generation=GenerationRule(
            kind=RULE_MISSING_CLAIM,
            property_id="P569",
            value_variable="birthDate",
        ),
    ),
    "missing_genre": PropertyDef(
        key="missing_genre",
        label="Genre",
        description="The musical genre or style (P136) of a musician.",
        category=CATEGORY_CLAIM,
        property_id="P136",
        display_label="Genre (P136)",
        message="Missing music genre",
        action="Add the genre (e.g., Afrobeats, Hip-hop)",
        difficulty="intermediate",
        hint=(
            "Check album liner notes, streaming service profiles, or music "
            "journalism about the artist."
        ),
        entity_types=("person",),
        topics=("musicians",),
        sort_order=20,
        generation=GenerationRule(
            kind=RULE_MISSING_CLAIM,
            property_id="P136",
            value_variable="genre",
        ),
    ),
    "missing_description": PropertyDef(
        key="missing_description",
        label="Description",
        description="The short English description stored on the item.",
        category=CATEGORY_DESCRIPTION,
        property_id="schema:description",
        display_label="Description",
        message="Missing description",
        action="Write a short description (e.g., 'Nigerian musician')",
        difficulty="beginner",
        hint=(
            "A one-line summary like 'Ghanaian highlife guitarist' helps tell "
            "items apart. Base it only on verifiable facts in the item."
        ),
        entity_types=("person",),
        topics=None,
        sort_order=30,
        generation=GenerationRule(
            kind=RULE_MISSING_DESCRIPTION,
            language="en",
        ),
    ),
    "missing_reference": PropertyDef(
        key="missing_reference",
        label="References",
        description="Unreferenced citizenship (P27) statements on the item.",
        category=CATEGORY_REFERENCE,
        property_id="P27",
        display_label="Reference",
        message="This item likely lacks references",
        action="Add a reliable source to support one of the statements",
        difficulty="intermediate",
        hint=(
            "Look for news articles, interviews, or databases like MusicBrainz "
            "and WorldCat. Always verify the source before citing it."
        ),
        entity_types=("person",),
        topics=None,
        sort_order=40,
        generation=GenerationRule(
            kind=RULE_MISSING_REFERENCE,
            property_id="P27",
            statement_variable="citizenshipStatement",
        ),
    ),
    "missing_official_website": PropertyDef(
        key="missing_official_website",
        label="Official website",
        description="The item's official website (P856).",
        category=CATEGORY_CLAIM,
        property_id="P856",
        display_label="Official website (P856)",
        message="Missing official website",
        action="Add an official website from a reliable source",
        difficulty="beginner",
        hint=(
            "Check the person's official site, a verified profile, or a "
            "reliable biography. Only add a site that is clearly official."
        ),
        entity_types=("person",),
        topics=None,
        sort_order=50,
        generation=GenerationRule(
            kind=RULE_MISSING_CLAIM,
            property_id="P856",
            value_variable="officialWebsite",
        ),
    ),
}


def get_topic(topic: str) -> Optional[TopicDef]:
    return TOPICS.get(topic)


def get_property(task_type: str) -> Optional[PropertyDef]:
    return PROPERTIES.get(task_type)


def is_property_implemented(task_type: str) -> bool:
    """Return whether a property can generate and validate tasks today."""
    prop = get_property(task_type)
    return bool(prop and prop.generation.is_implemented())


def ordered_properties() -> list[PropertyDef]:
    return sorted(PROPERTIES.values(), key=lambda prop: prop.sort_order)


def implemented_properties() -> list[PropertyDef]:
    """Registered properties that are ready to appear as task types."""
    return [prop for prop in ordered_properties() if prop.generation.is_implemented()]


def property_task_types() -> list[str]:
    """Ready, stable task IDs in task-generation priority order."""
    return [prop.key for prop in implemented_properties()]


def topic_options() -> list[tuple[str, str]]:
    return [("all", "All topics")] + [
        (topic.key, topic.label) for topic in TOPICS.values()
    ]


def property_options() -> list[tuple[str, str]]:
    return [("any", "Any missing property")] + [
        (prop.key, prop.label) for prop in implemented_properties()
    ]


def task_labels() -> dict[str, str]:
    return {prop.key: prop.label for prop in implemented_properties()}


def property_applicability_map() -> dict[str, list[str]]:
    """Ready task ID to applicable topic IDs; ``["*"]`` means every topic."""
    result = {}
    for prop in implemented_properties():
        allowed = applicable_topics(prop.key)
        if TOPICS and len(allowed) == len(TOPICS):
            result[prop.key] = ["*"]
        else:
            result[prop.key] = allowed
    return result


def _applies_to_specific_topic(prop: PropertyDef, topic: TopicDef) -> bool:
    entity_match = bool(set(prop.entity_types) & set(topic.entity_types))
    topic_match = prop.topics is None or topic.key in prop.topics
    return entity_match and topic_match


def property_applies_to_topic(task_type: str, topic: str) -> bool:
    """Return whether an implemented gap is relevant to a topic or entity type."""
    prop = get_property(task_type)
    if not prop or not prop.generation.is_implemented():
        return False

    if topic == "all":
        return any(_applies_to_specific_topic(prop, item) for item in TOPICS.values())

    topic_def = get_topic(topic)
    return bool(topic_def and _applies_to_specific_topic(prop, topic_def))


def applicable_properties(topic: str) -> list[PropertyDef]:
    return [
        prop for prop in implemented_properties()
        if property_applies_to_topic(prop.key, topic)
    ]


def applicable_topics(task_type: str) -> list[str]:
    prop = get_property(task_type)
    if not prop or not prop.generation.is_implemented():
        return []
    return [
        topic.key for topic in TOPICS.values()
        if _applies_to_specific_topic(prop, topic)
    ]


def validate_selection(topic: str, task_type: str) -> None:
    """Validate a user selection, raising ValueError with stable messages."""
    if topic != "all" and not get_topic(topic):
        raise ValueError(
            f"Unknown topic: '{topic}'. Supported: all, {', '.join(sorted(TOPICS))}"
        )

    if task_type == "any":
        return

    if not get_property(task_type):
        raise ValueError(
            f"Unknown task type: '{task_type}'. "
            f"Supported: any, {', '.join(sorted(property_task_types()))}"
        )

    if not is_property_implemented(task_type):
        raise ValueError(
            f"Task type '{task_type}' is registered but not implemented yet; "
            "it needs generation and validation rules."
        )

    if not property_applies_to_topic(task_type, topic):
        raise ValueError(
            f"Task type '{task_type}' does not apply to topic '{topic}'."
        )


def validate_selection_multi(topic: str, task_types: list[str]) -> None:
    """Validate multiple task types selection."""
    if topic != "all" and not get_topic(topic):
        raise ValueError(
            f"Unknown topic: '{topic}'. Supported: all, {', '.join(sorted(TOPICS))}"
        )

    if not task_types:
        raise ValueError("At least one task type must be selected")

    if "any" in task_types:
        if len(task_types) > 1:
            raise ValueError("'any' cannot be combined with other task types")
        return

    for task_type in task_types:
        if not get_property(task_type):
            raise ValueError(
                f"Unknown task type: '{task_type}'. "
                f"Supported: any, {', '.join(sorted(property_task_types()))}"
            )

        if not is_property_implemented(task_type):
            raise ValueError(
                f"Task type '{task_type}' is registered but not implemented yet; "
                "it needs generation and validation rules."
            )

        if not property_applies_to_topic(task_type, topic):
            raise ValueError(
                f"Task type '{task_type}' does not apply to topic '{topic}'."
            )


def gap_sparql(task_type: str) -> str:
    prop = get_property(task_type)
    if not prop:
        raise ValueError(f"Unknown task type: '{task_type}'")
    if not prop.generation.is_implemented():
        raise ValueError(
            f"Task type '{task_type}' is registered but not implemented yet."
        )
    return prop.generation.sparql_gap()


def is_gap_open(task_type: str, entity: dict[str, Any]) -> bool:
    prop = get_property(task_type)
    if not prop:
        # Unknown task types are kept so they are not silently dropped.
        return True
    return prop.generation.is_gap_open(entity)


def campaign_task_types_are_valid(campaigns: Iterable[dict[str, Any]]) -> bool:
    """Guard campaign definitions without changing their stable task IDs."""
    for campaign in campaigns:
        topic = campaign.get("topic")
        if topic != "all" and not get_topic(topic or ""):
            return False
        for task_type in campaign.get("task_types", []):
            if not property_applies_to_topic(task_type, topic or "all"):
                return False
    return True


# ================= LABEL LANGUAGES =================
# Item labels are hydrated from the Wikidata API (wbgetentities), never from
# the SPARQL label service. The language is chosen per request (``?lang=``),
# validated against this configuration, and resolved through a fixed chain:
#
#   selected language -> "mul" -> English -> stored label -> QID
#
# "mul" is Wikidata's language-neutral default label, used for names written
# the same way in every language (many people now have only a "mul" label).

LABEL_FALLBACK_LANGUAGE = "en"
LABEL_DEFAULT_FOR_ALL_LANGUAGES = "mul"

# Wikidata language codes Scout may request labels in: the interface
# languages plus widely used African and continental languages.
LABEL_LANGUAGES = (
    "en", "fr", "ha", "ig", "sw", "yo",
    "af", "am", "ar", "ff", "ln", "om", "pt", "rw", "so", "ti", "tw", "wo",
    "xh", "zu",
)

# Optional server default for requests that do not pass ``?lang=``.
LABEL_LANGUAGE_ENV = "SCOUT_LABEL_LANGUAGE"

_LANGUAGE_CODE = re.compile(r"^[a-z]{2,3}(-[a-z0-9]{2,8})*$")


def _validate_label_languages(codes: tuple[str, ...]) -> None:
    invalid = [code for code in codes if not _LANGUAGE_CODE.match(code)]
    if invalid:
        raise ValueError(f"Invalid label language codes: {invalid}")
    if len(set(codes)) != len(codes):
        raise ValueError("LABEL_LANGUAGES contains duplicates")
    if LABEL_FALLBACK_LANGUAGE not in codes:
        raise ValueError("LABEL_LANGUAGES must include the English fallback")
    if LABEL_DEFAULT_FOR_ALL_LANGUAGES in codes:
        raise ValueError("'mul' is a fallback, not a selectable label language")


_validate_label_languages(LABEL_LANGUAGES)


def normalize_label_language(value: Optional[str]) -> Optional[str]:
    """Return the configured code for ``value``, or ``None`` if unsupported.

    Matching ignores case and accepts ``_`` for ``-``; a regional variant falls
    back to its base language when only that is configured (``pt-BR`` -> ``pt``).
    """
    if not value or not isinstance(value, str):
        return None
    code = value.strip().lower().replace("_", "-")
    if not _LANGUAGE_CODE.match(code):
        return None
    if code in LABEL_LANGUAGES:
        return code
    base = code.split("-", 1)[0]
    return base if base in LABEL_LANGUAGES else None


def _configured_default() -> str:
    raw = os.environ.get(LABEL_LANGUAGE_ENV)
    code = normalize_label_language(raw)
    if raw and not code:
        logger.warning(
            "%s=%r is not a configured label language; using %r",
            LABEL_LANGUAGE_ENV, raw, LABEL_FALLBACK_LANGUAGE,
        )
    return code or LABEL_FALLBACK_LANGUAGE


DEFAULT_LABEL_LANGUAGE = _configured_default()


def resolve_label_language(value: Optional[str]) -> str:
    """Pick the label language for a request: valid ``value`` or the default."""
    return normalize_label_language(value) or DEFAULT_LABEL_LANGUAGE


def label_language_chain(language: str) -> tuple[str, ...]:
    """Ordered languages to try for a label, ending with the English fallback."""
    chain = (
        normalize_label_language(language) or DEFAULT_LABEL_LANGUAGE,
        LABEL_DEFAULT_FOR_ALL_LANGUAGES,
        LABEL_FALLBACK_LANGUAGE,
    )
    return tuple(dict.fromkeys(chain))


def validation_languages() -> tuple[str, ...]:
    """Languages wbgetentities must return for gap validation to work."""
    return tuple(dict.fromkeys(
        prop.generation.language
        for prop in implemented_properties()
        if prop.generation.kind == RULE_MISSING_DESCRIPTION
    ))


def entity_languages(language: str) -> tuple[str, ...]:
    """Every language one wbgetentities call needs for labels and validation."""
    return tuple(dict.fromkeys(label_language_chain(language) + validation_languages()))
