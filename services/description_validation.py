"""Server-side description validation for inline editing."""

import re

MAX_DESCRIPTION_LENGTH = 1000
VALID_LANGUAGE_CODES = frozenset({"en", "fr", "de", "es", "it", "pt", "ar", "ru", "zh", "ja"})


class InvalidDescriptionError(ValueError):
    """Raised when a submitted description fails validation."""


def _has_description_key(changes: dict) -> bool:
    """Check if changes dict contains a description key."""
    for key in ("description", "value", "text"):
        if key in changes:
            return True
    return False


def _get_description_value(changes: dict) -> str | None:
    """Return the first non-empty description value from known keys, or None."""
    for key in ("description", "value", "text"):
        if key in changes and isinstance(changes[key], str):
            return changes[key]
    return None


def _has_control_characters(text: str) -> bool:
    """Check if text contains any control characters (excluding whitespace)."""
    return any(ord(c) < 32 and c not in ("\n", "\r", "\t") for c in text)


def validate_description(description: str, language: str | None = None) -> str:
    """Validate and normalize a description string.

    Returns the normalized description (stripped, whitespace collapsed).
    Raises InvalidDescriptionError if validation fails.

    Rules:
    - Must not be empty or whitespace-only after stripping.
    - Must not exceed MAX_DESCRIPTION_LENGTH characters (after stripping).
    - If a language code is provided, it must be a valid ISO 639-1 code.
    - Control characters (other than \\n, \\r, \\t) are rejected.
    """
    if not isinstance(description, str):
        raise InvalidDescriptionError("Description must be a string")

    stripped = description.strip()

    if not stripped:
        raise InvalidDescriptionError("Description cannot be empty or whitespace-only")

    if len(stripped) > MAX_DESCRIPTION_LENGTH:
        raise InvalidDescriptionError(
            f"Description exceeds maximum length of {MAX_DESCRIPTION_LENGTH}"
        )

    if _has_control_characters(stripped):
        raise InvalidDescriptionError("Description contains invalid control characters")

    if language is not None:
        lang = language.strip().lower()
        if lang not in VALID_LANGUAGE_CODES:
            raise InvalidDescriptionError(
                f"Unsupported language code: {lang}. Supported codes: {', '.join(sorted(VALID_LANGUAGE_CODES))}"
            )

    # Normalize: collapse internal whitespace runs to single space
    normalized = re.sub(r"\s+", " ", stripped)

    return normalized


def validate_description_from_changes(changes: dict, language_key: str | None = None) -> str | None:
    """Extract and validate a description from a changes dict.

    Looks for keys: "description", "value", "text".
    Returns the normalized description string if present and valid,
    otherwise returns None.
    """
    # Check if any description key is present
    description_value = None
    for key in ("description", "value", "text"):
        if key in changes and isinstance(changes[key], str):
            description_value = changes[key]
            break

    if description_value is None:
        # No description key present; skip validation
        return None

    # Description key present; validate it (will raise InvalidDescriptionError
    # if empty/whitespace-only, too long, etc.)
    return validate_description(description_value, language_key)

