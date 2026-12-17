"""Throttling for repeated inline edit submissions."""

import hashlib
import logging
import math
import os
import threading
from collections import deque
from collections.abc import Mapping
from time import monotonic
from typing import Any, Optional

from flask import current_app, has_app_context, has_request_context, request, session

logger = logging.getLogger(__name__)

DEFAULT_MAX_REQUESTS = 8
DEFAULT_WINDOW_SECONDS = 60
MAX_MAX_REQUESTS = 1000
MAX_WINDOW_SECONDS = 3600
MAX_TRACKED_IDENTITIES = 5000

CONFIG_MAX_REQUESTS_KEY = "INLINE_EDIT_RATE_LIMIT_MAX"
ENV_MAX_REQUESTS = ("SCOUT_INLINE_EDIT_RATE_LIMIT", "INLINE_EDIT_RATE_LIMIT")
CONFIG_WINDOW_SECONDS_KEY = "INLINE_EDIT_RATE_WINDOW_SECONDS"
ENV_WINDOW_SECONDS = (
    "SCOUT_INLINE_EDIT_RATE_WINDOW_SECONDS",
    "SCOUT_INLINE_EDIT_RATE_WINDOW",
    "INLINE_EDIT_RATE_WINDOW_SECONDS",
)

_windows: dict[str, deque[float]] = {}
_lock = threading.Lock()


def _config_or_env_int(
    config_key: str,
    env_names: tuple[str, ...],
    default: int,
    minimum: int,
    maximum: int,
) -> int:
    raw: Any = None
    if has_app_context():
        raw = current_app.config.get(config_key)
    if raw is None:
        for name in env_names:
            if name in os.environ:
                raw = os.environ.get(name)
                break
    if raw is None or raw == "":
        return default

    try:
        value = int(raw)
    except (TypeError, ValueError):
        logger.warning(
            "%s=%r is not a valid integer; using %s",
            config_key,
            raw,
            default,
        )
        return default
    if value < minimum:
        logger.warning(
            "%s=%s is below the minimum; using %s",
            config_key,
            value,
            minimum,
        )
        return minimum
    if value > maximum:
        logger.warning(
            "%s=%s exceeds the maximum; using %s",
            config_key,
            value,
            maximum,
        )
        return maximum
    return value


def throttle_settings() -> tuple[int, int]:
    """Return the configured request allowance and window in seconds."""
    max_requests = _config_or_env_int(
        CONFIG_MAX_REQUESTS_KEY,
        ENV_MAX_REQUESTS,
        DEFAULT_MAX_REQUESTS,
        0,
        MAX_MAX_REQUESTS,
    )
    window_seconds = _config_or_env_int(
        CONFIG_WINDOW_SECONDS_KEY,
        ENV_WINDOW_SECONDS,
        DEFAULT_WINDOW_SECONDS,
        1,
        MAX_WINDOW_SECONDS,
    )
    return max_requests, window_seconds


def _request_identity() -> str:
    if not has_request_context():
        return "anonymous"
    user = session.get("user")
    if isinstance(user, Mapping):
        username = user.get("username")
        if isinstance(username, str) and username.strip():
            return f"user:{username.strip().casefold()}"
    csrf_token = session.get("inline_edit_csrf")
    if isinstance(csrf_token, str) and csrf_token:
        return f"session:{csrf_token}"
    if request.remote_addr:
        return f"ip:{request.remote_addr}"
    return "anonymous"


def _identity_key(identity: Optional[str]) -> str:
    value = identity or _request_identity()
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _cleanup_locked(now: float, window_seconds: int) -> None:
    stale = []
    for key, hits in list(_windows.items()):
        while hits and now - hits[0] >= window_seconds:
            hits.popleft()
        if not hits:
            stale.append(key)
    for key in stale:
        _windows.pop(key, None)

    if len(_windows) > MAX_TRACKED_IDENTITIES:
        oldest = sorted(
            _windows,
            key=lambda key: _windows[key][-1],
        )[:-MAX_TRACKED_IDENTITIES]
        for key in oldest:
            _windows.pop(key, None)


def check_inline_edit_rate_limit(
    identity: Optional[str] = None,
    now: Optional[float] = None,
) -> Optional[dict[str, Any]]:
    """Record one request and return a throttling decision when over budget."""
    max_requests, window_seconds = throttle_settings()
    if max_requests == 0:
        return None

    key = _identity_key(identity)
    current_time = monotonic() if now is None else now
    with _lock:
        hits = _windows.setdefault(key, deque())
        while hits and current_time - hits[0] >= window_seconds:
            hits.popleft()

        decision: Optional[dict[str, Any]] = None
        if len(hits) >= max_requests:
            retry_after = max(
                1,
                math.ceil(window_seconds - (current_time - hits[0])),
            )
            decision = {
                "status": "rate_limited",
                "code": "edit_rate_limited",
                "error": (
                    "Too many edit requests. "
                    f"Try again in {retry_after} seconds."
                ),
                "retryAfter": retry_after,
                "retryAfterSeconds": retry_after,
                "limit": max_requests,
                "windowSeconds": window_seconds,
            }
        else:
            hits.append(current_time)
        _cleanup_locked(current_time, window_seconds)
        return decision


def reset_edit_throttle() -> None:
    """Clear in-memory throttling state, primarily for tests."""
    with _lock:
        _windows.clear()
