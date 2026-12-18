"""Security checks and validation for inline task edit requests."""

import logging
import re
import secrets
from collections.abc import Mapping
from typing import Any, Optional

from flask import session

from services import edit_error_codes as codes
from services.feature_flags import inline_editing_enabled, read_only_mode
from services.property_catalog import (
    entity_languages,
    is_gap_open,
    label_language_chain,
)
from utils.wikidata_api import get_entities

logger = logging.getLogger(__name__)

# A save should not wait long on Wikidata: one quick attempt, then fail open.
CHECK_TIMEOUT_SECONDS = 5

CSRF_SESSION_KEY = "inline_edit_csrf"
QID_PATTERN = re.compile(r"^Q\d{1,19}$")
TASK_TYPE_PATTERN = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


class EditRequestError(ValueError):
    """A rejected edit request, with a stable code for the frontend."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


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


def inline_edit_write_error() -> Optional[tuple[int, str, str]]:
    """Return an error status/code/message when inline edit writes are disabled."""
    if not inline_editing_enabled():
        return 403, codes.EDITING_DISABLED, "Inline editing is disabled."
    if read_only_mode():
        return (
            403, codes.READ_ONLY,
            "Scout is in read-only mode; inline edits are disabled.",
        )
    return None


def validate_inline_edit_request(payload: Any) -> dict[str, Any]:
    """Validate the basic shape of an inline edit JSON request."""
    if not isinstance(payload, Mapping):
        raise EditRequestError(codes.INVALID_REQUEST, "Invalid edit request.")
    qid = payload.get("qid")
    if not isinstance(qid, str) or not QID_PATTERN.fullmatch(qid.strip()):
        raise EditRequestError(codes.INVALID_QID, "Invalid qid.")
    task_type = payload.get("taskType")
    if (
        not isinstance(task_type, str)
        or not TASK_TYPE_PATTERN.fullmatch(task_type.strip())
    ):
        raise EditRequestError(codes.INVALID_TASK_TYPE, "Invalid taskType.")
    changes = payload.get("changes", {})
    if changes is None:
        changes = {}
    if not isinstance(changes, Mapping):
        raise EditRequestError(codes.INVALID_CHANGES, "Invalid edit changes.")
    return {
        "qid": qid.strip(),
        "taskType": task_type.strip(),
        "changes": dict(changes),
    }


def edit_gap_already_resolved(
    qid: str, task_type: str, language: Any = None
) -> bool:
    """Return True when someone else has already filled this task's gap.

    This is a best-effort check against current Wikidata data. If Wikidata
    cannot be reached or the item is unknown, it returns False so the edit is
    accepted as before.
    """
    requested = language if isinstance(language, str) else ""
    chain = label_language_chain(requested)
    try:
        entities = get_entities(
            [qid],
            languages="|".join(entity_languages(chain[0])),
            attempts=1,
            timeout=CHECK_TIMEOUT_SECONDS,
        )
    except Exception as exc:
        logger.warning(
            "already_resolved_check_failed exception_type=%s",
            type(exc).__name__,
        )
        return False
    entity = entities.get(qid)
    if entity is None:
        return False
    return not is_gap_open(task_type, entity, chain[0])
