
import pytest

from services.description_payload import build_description_payload


def test_builds_english_description_payload():
    assert build_description_payload("Nigerian musician", "en") == {
        "descriptions": {
            "en": {
                "language": "en",
                "value": "Nigerian musician",
            }
        }
    }


def test_builds_french_description_payload():
    assert build_description_payload("Musicien nigérian", "fr") == {
        "descriptions": {
            "fr": {
                "language": "fr",
                "value": "Musicien nigérian",
            }
        }
    }


def test_normalizes_description_whitespace():
    payload = build_description_payload(
        "  Nigerian   musician \n and   songwriter  ",
        "en",
    )

    assert payload["descriptions"]["en"]["value"] == (
        "Nigerian musician and songwriter"
    )


def test_rejects_empty_description():
    with pytest.raises(ValueError):
        build_description_payload("   \n  ", "en")


def test_rejects_unsupported_language():
    with pytest.raises(ValueError):
        build_description_payload("Nigerian musician", "zz")


def test_rejects_invalid_language_format():
    with pytest.raises(ValueError):
        build_description_payload("Nigerian musician", "English")


def test_normalizes_regional_language_variant():
    payload = build_description_payload("Portuguese description", "pt-BR")

    assert "pt" in payload["descriptions"]
    assert "pt-BR" not in payload["descriptions"]
  
