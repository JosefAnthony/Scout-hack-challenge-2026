import pytest

from services.edit_summary import (
    MAX_EDIT_SUMMARY_LENGTH,
    SCOUT_ATTRIBUTION,
    SUPPORTED_SUMMARY_TASK_TYPES,
    build_edit_summary,
    enforce_summary_length,
)
from utils import user_agent


@pytest.mark.parametrize(
    ("task_type", "changes", "expected"),
    [
        ("missing_birthdate", {}, "Added date of birth (P569) via Scout"),
        ("missing_genre", {"genre": "Q11399"}, "Added genre (P136) via Scout"),
        ("missing_description", {"language": "en"}, "Added description (en) via Scout"),
        ("missing_description", {"language": "pt-br"}, "Added description (pt-br) via Scout"),
        ("missing_description", {}, "Added description via Scout"),
        (
            "missing_reference",
            {"statement": "Q42$ABC-123"},
            "Added a reference via Scout",
        ),
        ("missing_official_website", {}, "Added official website (P856) via Scout"),
        ("missing_place_of_birth", {}, "Added place of birth (P19) via Scout"),
    ],
)
def test_build_edit_summary_for_each_supported_task_type(task_type, changes, expected):
    assert build_edit_summary(task_type, changes) == expected


def test_every_supported_task_type_has_attributed_summary_within_limit():
    assert SUPPORTED_SUMMARY_TASK_TYPES == {
        "missing_birthdate",
        "missing_genre",
        "missing_description",
        "missing_reference",
        "missing_official_website",
        "missing_place_of_birth",
    }
    for task_type in SUPPORTED_SUMMARY_TASK_TYPES:
        summary = build_edit_summary(task_type)
        assert summary.endswith(f" {SCOUT_ATTRIBUTION}")
        assert len(summary) <= MAX_EDIT_SUMMARY_LENGTH


@pytest.mark.parametrize("task_type", ["missing_place_of_death", "missing_future_type", ""])
def test_build_edit_summary_rejects_unsupported_task_types(task_type):
    with pytest.raises(ValueError, match="No edit summary"):
        build_edit_summary(task_type)


def test_summary_excludes_user_provided_free_text():
    changes = {
        "label": "Private note: call me on +1 555 0100",
        "action": "secret guidance text",
        "hint": "user@example.org",
        "statement": "Q42$SECRET",
        "language": "en; DROP TABLE",
    }
    for task_type in SUPPORTED_SUMMARY_TASK_TYPES:
        summary = build_edit_summary(task_type, changes)
        for value in changes.values():
            assert value not in summary
        assert "555" not in summary
        assert "@" not in summary
    assert build_edit_summary("missing_description", changes) == (
        "Added description via Scout"
    )


def test_enforce_summary_length_keeps_attribution_and_limit():
    long_summary = "Added " + "x" * 800 + f" {SCOUT_ATTRIBUTION}"
    trimmed = enforce_summary_length(long_summary)
    assert len(trimmed) == MAX_EDIT_SUMMARY_LENGTH
    assert trimmed.endswith(f"… {SCOUT_ATTRIBUTION}")


def test_enforce_summary_length_without_attribution_and_short_values():
    assert enforce_summary_length("a" * 600).endswith("…")
    assert len(enforce_summary_length("a" * 600)) == MAX_EDIT_SUMMARY_LENGTH
    assert enforce_summary_length("Short  summary ") == "Short summary"
    exact = "a" * MAX_EDIT_SUMMARY_LENGTH
    assert enforce_summary_length(exact) == exact


def test_user_agent_is_defined_in_one_place():
    assert user_agent.USER_AGENT == "Scout/1.0 (https://scout.toolforge.org)"
    assert user_agent.get_user_agent() == user_agent.USER_AGENT
    assert user_agent.user_agent_headers() == {"User-Agent": user_agent.USER_AGENT}


def test_wikidata_requests_use_central_user_agent(monkeypatch):
    import requests

    from services import contributions
    from utils import fetcher, wikidata_api

    seen = []

    class FakeResponse:
        status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return {"entities": {}, "results": {"bindings": []}, "query": {"usercontribs": []}}

    def fake_get(*args, **kwargs):
        seen.append(kwargs.get("headers", {}).get("User-Agent"))
        return FakeResponse()

    monkeypatch.setattr(requests, "get", fake_get)
    monkeypatch.setattr(wikidata_api.requests, "get", fake_get)
    monkeypatch.setattr(fetcher.requests, "get", fake_get)
    monkeypatch.setattr(contributions.requests, "get", fake_get)

    wikidata_api.get_entities(["Q42"])
    fetcher.run_query("SELECT ?item WHERE { }")
    try:
        contributions.fetch_contribution_page("Example")
    except Exception:
        pass

    assert seen
    assert set(seen) == {user_agent.USER_AGENT}
