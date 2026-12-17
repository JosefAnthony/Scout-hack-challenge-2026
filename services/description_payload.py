
"""Build safe Wikidata description update payloads."""

from services.property_catalog import normalize_label_language


def build_description_payload(description: str, language: str) -> dict:
    """Build a Wikidata description payload for one supported language."""
    if not isinstance(description, str):
        raise ValueError("Description must be a string.")

    if not isinstance(language, str):
        raise ValueError("Language code must be a string.")

    normalized_description = " ".join(description.split())
    normalized_language = normalize_label_language(language)

    if not normalized_description:
        raise ValueError("Description cannot be empty.")

    if not normalized_language:
        raise ValueError("Unsupported description language.")

    return {
        "descriptions": {
            normalized_language: {
                "language": normalized_language,
                "value": normalized_description,
            }
        }
    }
    
