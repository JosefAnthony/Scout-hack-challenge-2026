"""Central User-Agent configuration for Scout's Wikimedia requests."""

USER_AGENT = "Scout/1.0 (https://scout.toolforge.org)"


def get_user_agent() -> str:
    """Return the User-Agent Scout sends to Wikidata and Wikimedia APIs."""
    return USER_AGENT


def user_agent_headers() -> dict[str, str]:
    """Return request headers carrying Scout's User-Agent."""
    return {"User-Agent": get_user_agent()}
