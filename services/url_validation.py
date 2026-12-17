"""Server-side URL validation for inline editing."""

import re
from urllib.parse import urlparse

MAX_URL_LENGTH = 2048
_URL_SCHEME_PATTERN = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
_UNSAFE_SCHEMES = frozenset({"javascript", "data", "vbscript", "file", "mailto", "tel"})
_URL_KEYS = ("url", "value", "website", "official_website", "officialWebsite", "claim", "newValue")


class InvalidUrlError(ValueError):
    """Raised when a submitted URL fails validation."""


def _extract_url(changes: dict) -> str | None:
    """Return the first non-empty URL-like value from known keys."""
    for key in _URL_KEYS:
        value = changes.get(key)
        if isinstance(value, str):
            stripped = value.strip()
            if stripped:
                return stripped
    return None


def validate_url(url: str) -> str:
    """Validate and normalize a URL.

    Returns the normalized URL (scheme lowercased, whitespace stripped).
    Raises InvalidUrlError if the URL is invalid.
    """
    if not isinstance(url, str):
        raise InvalidUrlError("URL must be a string")

    url = url.strip()
    if not url:
        raise InvalidUrlError("URL cannot be empty")

    if len(url) > MAX_URL_LENGTH:
        raise InvalidUrlError(f"URL exceeds maximum length of {MAX_URL_LENGTH}")

    # Check for unsafe schemes (case-insensitive)
    scheme_match = _URL_SCHEME_PATTERN.match(url)
    if scheme_match:
        scheme = scheme_match.group(0)[:-1].lower()  # remove trailing ':'
        if scheme in _UNSAFE_SCHEMES:
            raise InvalidUrlError(f"Unsafe URL scheme: {scheme}")

    # Parse URL
    parsed = urlparse(url)
    if parsed.scheme.lower() not in ("http", "https"):
        raise InvalidUrlError("Only HTTP and HTTPS URLs are allowed")

    if not parsed.netloc:
        raise InvalidUrlError("URL must contain a valid host")

    # Reject URLs with credentials (user:pass@host)
    if "@" in parsed.netloc and not parsed.netloc.startswith("["):
        # IPv6 addresses contain colons and are enclosed in []
        # Simple check: if there's an '@' and not an IPv6 literal
        raise InvalidUrlError("URLs with embedded credentials are not allowed")

    # Normalize scheme and host to lowercase
    normalized = parsed._replace(
        scheme=parsed.scheme.lower(), netloc=parsed.netloc.lower()
    ).geturl()
    return normalized


def validate_official_website_url(changes: dict) -> str | None:
    """Extract and validate the official website URL from changes.

    Returns the normalized URL if present and valid, otherwise None.
    Raises InvalidUrlError if a URL is present but invalid.
    """
    url = _extract_url(changes)
    if url is None:
        return None
    return validate_url(url)
