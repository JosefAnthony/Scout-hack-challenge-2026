
"""Build safe Wikidata description update payloads."""

import re


LANGUAGE_CODE_PATTERN = re.compile(
    r"^[a-z]{2,3}(?:-[A-Za-z0-9]{2,8})*$"
)


def build_description_payload(
    description: str,
    language: str,
) -> dict:
    """Build a Wikidata payload for one language's description only.

    Whitespace is normalized and empty descriptions or invalid language
    codes are rejected.
    """
    if not isinstance(description, str):
        raise ValueError("Description must be a string.")

    if not isinstance(language, str):
        raise ValueError("Language code must be a string.")

    normalized_description = " ".join(description.split())
    normalized_language = language.strip()

    if not normalized_description:
        raise ValueError("Description cannot be empty.")

    if not LANGUAGE_CODE_PATTERN.fullmatch(normalized_language):
        raise ValueError("Invalid description language code.")

    return {
        "descriptions": {
            normalized_language: {
                "language": normalized_language,
                "value": normalized_description,
            }
        }
    }
  
