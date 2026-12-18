"""Interface languages and translated messages.

Messages live in ``translations/<code>.json`` using the Wikimedia "banana"
JSON format that translatewiki.net understands: one flat object of
``"message-key": "text"`` pairs plus an ``@metadata`` block. Adding a language
only requires adding a file; ``qqq.json`` documents each message for
translators and is never offered as an interface language.

The interface language for a request is chosen in this order:

1. ``?uselang=xx`` (MediaWiki convention), for that page view only;
2. the ``scout_lang`` preference cookie set by the language selector;
3. the browser's ``Accept-Language`` header;
4. English.

Anything unsupported or malformed at any step is ignored, so the next step
applies and English is always the final fallback. A message missing from a
translation falls back to English, then to the message key itself.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional

from markupsafe import Markup, escape

logger = logging.getLogger(__name__)

TRANSLATIONS_DIR = Path(__file__).resolve().parent.parent / "translations"
DEFAULT_LANGUAGE = "en"
DOCUMENTATION_CODE = "qqq"

COOKIE_NAME = "scout_lang"
COOKIE_MAX_AGE = 60 * 60 * 24 * 365  # one year
QUERY_PARAM = "uselang"

# BCP 47-ish: a primary subtag plus optional subtags, e.g. "fr", "pt-br".
_CODE_PATTERN = re.compile(r"^[a-z]{2,3}(-[a-z0-9]{2,8})*$")
_PARAM_PATTERN = re.compile(r"\$(\d+)")


@dataclass(frozen=True)
class Language:
    code: str
    name: str  # autonym: the language's name in that language
    english_name: str = ""
    dir: str = "ltr"


def _load_catalog(directory: Path):
    languages: dict[str, Language] = {}
    messages: dict[str, dict[str, str]] = {}

    for path in sorted(directory.glob("*.json")):
        code = path.stem.lower()
        if code == DOCUMENTATION_CODE or not _CODE_PATTERN.match(code):
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            logger.error("Skipping unreadable translation file %s: %s", path, exc)
            continue

        metadata = data.pop("@metadata", {}) or {}
        text_dir = metadata.get("dir", "ltr")
        languages[code] = Language(
            code=code,
            name=metadata.get("name") or code,
            english_name=metadata.get("englishName") or metadata.get("name") or code,
            dir=text_dir if text_dir in ("ltr", "rtl") else "ltr",
        )
        messages[code] = {
            key: value for key, value in data.items() if isinstance(value, str)
        }

    if DEFAULT_LANGUAGE not in languages:
        raise RuntimeError(
            f"{directory / (DEFAULT_LANGUAGE + '.json')} is required: it is the "
            "fallback for every other language"
        )
    return languages, messages


LANGUAGES, MESSAGES = _load_catalog(TRANSLATIONS_DIR)


def available_languages() -> list[Language]:
    """Supported interface languages, English first, then by code."""
    return sorted(
        LANGUAGES.values(),
        key=lambda lang: (lang.code != DEFAULT_LANGUAGE, lang.code),
    )


def get_language(code: str) -> Language:
    return LANGUAGES.get(code) or LANGUAGES[DEFAULT_LANGUAGE]


def normalize_language(value: Optional[str]) -> Optional[str]:
    """Map a requested code to a supported one, or ``None``.

    Matching is case-insensitive, accepts ``_`` for ``-`` and falls back from
    a regional variant to its base language (``fr-CA`` -> ``fr``).
    """
    if not value or not isinstance(value, str):
        return None
    code = value.strip().lower().replace("_", "-")
    if not _CODE_PATTERN.match(code):
        return None
    if code in LANGUAGES:
        return code
    base = code.split("-", 1)[0]
    return base if base in LANGUAGES else None


def _from_accept_language(header_values: Iterable[str]) -> Optional[str]:
    for value in header_values:
        code = normalize_language(value)
        if code:
            return code
    return None


def resolve_language(request) -> str:
    """Pick the interface language code for a Flask request."""
    stored = None
    try:
        from flask import session

        prefs = session.get("preferences") or {}
        stored = prefs.get("locale")
        if not stored:
            user = session.get("user") or {}
            username = user.get("username")
            if username:
                # Lazy import avoids a circular dependency during app startup.
                from services.preferences_service import get_preferences

                stored = get_preferences(username).get("locale")
    except Exception:
        stored = None

    return (
        normalize_language(request.args.get(QUERY_PARAM))
        or normalize_language(request.cookies.get(COOKIE_NAME))
        or normalize_language(stored)
        or _from_accept_language(request.accept_languages.values())
        or DEFAULT_LANGUAGE
    )


def messages_with_prefix(prefix: str, language: str) -> dict[str, str]:
    """Return unescaped messages for scripts, with English filling any gaps."""
    merged = {**MESSAGES[DEFAULT_LANGUAGE], **MESSAGES.get(language, {})}
    return {key: text for key, text in merged.items() if key.startswith(prefix)}


def translate(key: str, language: str, *params) -> Markup:
    """Return the message ``key`` in ``language`` as safe HTML.

    The message text is escaped; ``$1``, ``$2``… are replaced with ``params``,
    which are escaped too unless they are already ``Markup`` (e.g. a link
    built in a template).
    """
    text = MESSAGES.get(language, {}).get(key)
    if text is None:
        text = MESSAGES[DEFAULT_LANGUAGE].get(key)
    if text is None:
        logger.warning("Missing interface message: %s", key)
        return escape(key)

    escaped_params = [escape(param) for param in params]

    def substitute(match):
        index = int(match.group(1)) - 1
        if 0 <= index < len(escaped_params):
            return str(escaped_params[index])
        return match.group(0)

    return Markup(_PARAM_PATTERN.sub(substitute, str(escape(text))))
