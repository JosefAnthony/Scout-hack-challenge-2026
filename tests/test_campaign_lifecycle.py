import pytest

from services import campaign_lifecycle as lifecycle


def test_campaign_state_derivation_covers_all_documented_states():
    assert lifecycle.derive_campaign_state(
        is_published=False,
        has_publication_history=False,
    ) == lifecycle.DRAFT
    assert lifecycle.derive_campaign_state(
        is_published=True,
        has_publication_history=True,
    ) == lifecycle.PUBLISHED
    assert lifecycle.derive_campaign_state(
        is_published=False,
        has_publication_history=True,
    ) == lifecycle.UNPUBLISHED
    assert lifecycle.derive_campaign_state(
        is_published=False,
        has_publication_history=True,
        archived=True,
    ) == lifecycle.ARCHIVED
    assert lifecycle.derive_campaign_state(
        is_published=True,
        has_publication_history=True,
        archived=True,
    ) == lifecycle.ARCHIVED


def test_implemented_publication_transitions_are_maintainer_only():
    implemented = {
        (rule.source, rule.action): rule.target
        for rule in lifecycle.TRANSITION_RULES.values()
        if rule.implemented
    }

    assert implemented == {
        (lifecycle.DRAFT, "edit"): lifecycle.DRAFT,
        (lifecycle.DRAFT, "publish"): lifecycle.PUBLISHED,
        (lifecycle.PUBLISHED, "edit"): lifecycle.PUBLISHED,
        (lifecycle.PUBLISHED, "unpublish"): lifecycle.UNPUBLISHED,
        (lifecycle.UNPUBLISHED, "edit"): lifecycle.UNPUBLISHED,
        (lifecycle.UNPUBLISHED, "publish"): lifecycle.PUBLISHED,
    }
    assert all(
        rule.allowed_roles == frozenset({lifecycle.MAINTAINER_ROLE})
        for rule in lifecycle.TRANSITION_RULES.values()
    )
    assert lifecycle.can_transition(
        lifecycle.DRAFT,
        "publish",
        lifecycle.MAINTAINER_ROLE,
    )
    assert not lifecycle.can_transition(
        lifecycle.DRAFT,
        "publish",
        lifecycle.PUBLIC_ROLE,
    )
    assert not lifecycle.can_transition(
        lifecycle.DRAFT,
        "publish",
        lifecycle.SIGNED_IN_ROLE,
    )


def test_published_campaign_must_unpublish_before_archiving():
    assert lifecycle.get_transition(
        lifecycle.PUBLISHED,
        "archive",
    ) is None
    with pytest.raises(lifecycle.CampaignLifecycleError, match="not allowed"):
        lifecycle.validate_transition(
            lifecycle.PUBLISHED,
            "archive",
            lifecycle.MAINTAINER_ROLE,
        )

    rule = lifecycle.validate_transition(
        lifecycle.PUBLISHED,
        "unpublish",
        lifecycle.MAINTAINER_ROLE,
    )
    assert rule.target == lifecycle.UNPUBLISHED


def test_archived_transitions_are_specified_but_not_implemented_yet():
    archive = lifecycle.validate_transition(
        lifecycle.UNPUBLISHED,
        "archive",
        lifecycle.MAINTAINER_ROLE,
    )
    assert archive.target == lifecycle.ARCHIVED
    assert archive.implemented is False

    with pytest.raises(lifecycle.CampaignLifecycleError, match="not implemented"):
        lifecycle.validate_transition(
            lifecycle.UNPUBLISHED,
            "archive",
            lifecycle.MAINTAINER_ROLE,
            implemented_only=True,
        )

    restore = lifecycle.validate_transition(
        lifecycle.ARCHIVED,
        "restore",
        lifecycle.MAINTAINER_ROLE,
    )
    assert restore.target is None
    assert restore.implemented is False
    assert lifecycle.restored_state(has_publication_history=False) == (
        lifecycle.DRAFT
    )
    assert lifecycle.restored_state(has_publication_history=True) == (
        lifecycle.UNPUBLISHED
    )


def test_archived_campaigns_are_read_only_and_not_directly_publishable():
    assert lifecycle.get_transition(lifecycle.ARCHIVED, "edit") is None
    assert lifecycle.get_transition(lifecycle.ARCHIVED, "publish") is None
    assert {
        rule.action
        for rule in lifecycle.allowed_transitions(
            lifecycle.ARCHIVED,
            lifecycle.MAINTAINER_ROLE,
        )
    } == {"restore"}


def test_no_persistent_review_state_is_defined():
    assert lifecycle.STATES == (
        lifecycle.DRAFT,
        lifecycle.PUBLISHED,
        lifecycle.UNPUBLISHED,
        lifecycle.ARCHIVED,
    )
    assert not any(
        state in {"review", "pending_review", "in_review"}
        for state in lifecycle.STATES
    )
