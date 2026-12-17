"""Canonical campaign lifecycle states and transition rules.

The lifecycle specification is documented in ``docs/campaign-lifecycle.md``.
Draft, published, and unpublished transitions are implemented today.
Archived is part of the stored status vocabulary and future specification;
archive/restore routes and actions are not implemented yet.
"""

from dataclasses import dataclass

DRAFT = "draft"
PUBLISHED = "published"
UNPUBLISHED = "unpublished"
ARCHIVED = "archived"

STATES = (DRAFT, PUBLISHED, UNPUBLISHED, ARCHIVED)

PUBLIC_ROLE = "public"
SIGNED_IN_ROLE = "signed_in_editor"
MAINTAINER_ROLE = "campaign_maintainer"
SYSTEM_ROLE = "system"


class CampaignLifecycleError(ValueError):
    """Raised when a lifecycle transition is not allowed."""


@dataclass(frozen=True)
class TransitionRule:
    source: str
    action: str
    target: str | None
    allowed_roles: frozenset[str]
    implemented: bool
    summary: str


TRANSITION_RULES = {
    (DRAFT, "edit"): TransitionRule(
        DRAFT,
        "edit",
        DRAFT,
        frozenset({MAINTAINER_ROLE}),
        True,
        "Save configuration changes to a private draft.",
    ),
    (DRAFT, "publish"): TransitionRule(
        DRAFT,
        "publish",
        PUBLISHED,
        frozenset({MAINTAINER_ROLE}),
        True,
        "Make a reviewed draft publicly visible.",
    ),
    (DRAFT, "archive"): TransitionRule(
        DRAFT,
        "archive",
        ARCHIVED,
        frozenset({MAINTAINER_ROLE}),
        False,
        "Retire an abandoned draft without deleting it.",
    ),
    (PUBLISHED, "edit"): TransitionRule(
        PUBLISHED,
        "edit",
        PUBLISHED,
        frozenset({MAINTAINER_ROLE}),
        True,
        "Save changes to a published campaign; changes are public immediately.",
    ),
    (PUBLISHED, "unpublish"): TransitionRule(
        PUBLISHED,
        "unpublish",
        UNPUBLISHED,
        frozenset({MAINTAINER_ROLE}),
        True,
        "Hide a published campaign while retaining its configuration.",
    ),
    (UNPUBLISHED, "edit"): TransitionRule(
        UNPUBLISHED,
        "edit",
        UNPUBLISHED,
        frozenset({MAINTAINER_ROLE}),
        True,
        "Revise a hidden campaign before republishing.",
    ),
    (UNPUBLISHED, "publish"): TransitionRule(
        UNPUBLISHED,
        "publish",
        PUBLISHED,
        frozenset({MAINTAINER_ROLE}),
        True,
        "Republish a previously published campaign.",
    ),
    (UNPUBLISHED, "archive"): TransitionRule(
        UNPUBLISHED,
        "archive",
        ARCHIVED,
        frozenset({MAINTAINER_ROLE}),
        False,
        "Retire a hidden campaign without deleting its data.",
    ),
    (ARCHIVED, "restore"): TransitionRule(
        ARCHIVED,
        "restore",
        None,
        frozenset({MAINTAINER_ROLE}),
        False,
        "Restore to the prior hidden state (draft or unpublished).",
    ),
}


def derive_campaign_state(is_published, has_publication_history, archived=False):
    """Return the lifecycle state for stored campaign flags.

    ``archived`` is supplied by the future archive migration. Until then,
    callers omit it and archived campaigns cannot exist in the database.
    """
    if archived:
        return ARCHIVED
    if is_published:
        return PUBLISHED
    if has_publication_history:
        return UNPUBLISHED
    return DRAFT


def restored_state(has_publication_history):
    """Return the hidden state to use when an archived campaign is restored."""
    return UNPUBLISHED if has_publication_history else DRAFT


def get_transition(source, action):
    """Return the rule for ``source`` + ``action``, or ``None``."""
    return TRANSITION_RULES.get((source, action))


def allowed_transitions(source, role):
    """Return transition rules available to ``role`` from ``source``."""
    return tuple(
        rule
        for (rule_source, _action), rule in TRANSITION_RULES.items()
        if rule_source == source and role in rule.allowed_roles
    )


def can_transition(source, action, role):
    """Return whether ``role`` may perform ``action`` from ``source``."""
    rule = get_transition(source, action)
    return rule is not None and role in rule.allowed_roles


def validate_transition(source, action, role, implemented_only=False):
    """Return the rule or raise ``CampaignLifecycleError`` with a clear reason."""
    rule = get_transition(source, action)
    if rule is None:
        raise CampaignLifecycleError(
            f"Action '{action}' is not allowed from state '{source}'."
        )
    if role not in rule.allowed_roles:
        raise CampaignLifecycleError(
            f"Role '{role}' cannot perform '{action}' from state '{source}'."
        )
    if implemented_only and not rule.implemented:
        raise CampaignLifecycleError(
            f"Action '{action}' is specified but not implemented yet."
        )
    return rule
