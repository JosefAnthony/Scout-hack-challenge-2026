"""Translation catalog loading and server-side fallback helpers."""

import json
from pathlib import Path
from typing import Any, Mapping, Optional

DEFAULT_LOCALE = "en"
DEFAULT_FALLBACK_MESSAGE = "Something went wrong. Please try again."
CATALOG_DIR = Path(__file__).resolve().parent.parent / "static" / "locales"


def load_catalog(locale: str) -> dict[str, str]:
    path = CATALOG_DIR / f"{locale}.json"
    with path.open("r", encoding="utf-8") as catalog_file:
        data = json.load(catalog_file)
    if not isinstance(data, dict):
        raise ValueError(f"Translation catalog '{locale}' must be an object.")
    return {
        str(key): str(value)
        for key, value in data.items()
        if isinstance(key, str) and isinstance(value, str)
    }


TRANSLATION_CATALOGS: dict[str, dict[str, str]] = {
    DEFAULT_LOCALE: load_catalog(DEFAULT_LOCALE),
}


def translation_bundles() -> dict[str, dict[str, str]]:
    """Return JSON-safe copies of all frontend translation catalogs."""
    return {
        locale: dict(catalog)
        for locale, catalog in TRANSLATION_CATALOGS.items()
    }


def _interpolate(template: str, params: Optional[Mapping[str, Any]]) -> str:
    if not params:
        return template

    def replace(match):
        name = match.group(1)
        if name not in params or params[name] is None:
            return ""
        return str(params[name])

    import re

    return re.sub(r"\{([A-Za-z0-9_]+)\}", replace, template)


def translate_message(
    key: str,
    locale: str = DEFAULT_LOCALE,
    params: Optional[Mapping[str, Any]] = None,
) -> str:
    """Resolve a localization key with locale and English fallbacks."""
    candidates: list[str] = []
    if isinstance(locale, str) and locale.strip():
        normalized = locale.strip().lower()
        candidates.append(normalized)
        if "-" in normalized:
            candidates.append(normalized.split("-", 1)[0])
    if DEFAULT_LOCALE not in candidates:
        candidates.append(DEFAULT_LOCALE)

    for candidate in candidates:
        catalog = TRANSLATION_CATALOGS.get(candidate)
        if catalog and isinstance(catalog.get(key), str) and catalog[key].strip():
            return _interpolate(catalog[key], params)

    for candidate in candidates:
        catalog = TRANSLATION_CATALOGS.get(candidate)
        fallback = catalog.get("errors.fallback") if catalog else None
        if isinstance(fallback, str) and fallback.strip():
            return _interpolate(fallback, params)
    return DEFAULT_FALLBACK_MESSAGE
