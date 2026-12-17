"""Session and write-permission checks for inline task edit requests.

These helpers are Flask-aware and intentionally kept outside the core edit
service module so edit models and service interfaces remain independently
testable.
"""

import secrets
from typing import Any, Optional

from flask import session

from services.feature_flags import inline_editing_enabled, read_only_mode

CSRF_SESSION_KEY = "inline_edit_csrf"


def inline_edit_csrf_token() -> str:
    """Return the session-bound CSRF token used by inline edit requests."""
    token = session.get(CSRF_SESSION_KEY)
    if not isinstance(token, str) or not token:
        token = secrets.token_urlsafe(32)
        session[CSRF_SESSION_KEY] = token
    return token


def validate_inline_edit_csrf_token(submitted_token: Any) -> bool:
    """Return whether a submitted token matches the session CSRF token."""
    expected = session.get(CSRF_SESSION_KEY, "")
    if not isinstance(submitted_token, str) or not isinstance(expected, str):
        return False
    if not submitted_token or not expected:
        return False
    return secrets.compare_digest(submitted_token, expected)


def inline_edit_write_error_response() -> Optional[tuple[int, str, str]]:
    """Return status, message, and code when inline edit writes are disabled."""
    if not inline_editing_enabled():
        return 403, "Inline editing is disabled.", "feature_disabled"
    if read_only_mode():
        return (
            403,
            "Scout is in read-only mode; inline edits are disabled.",
            "read_only_mode",
        )
    return None


def inline_edit_write_error() -> Optional[tuple[int, str]]:
    """Return an error status/message when inline edit writes are disabled."""
    response = inline_edit_write_error_response()
    return None if response is None else response[:2]
