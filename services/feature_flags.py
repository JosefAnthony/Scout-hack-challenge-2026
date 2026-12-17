"""Runtime feature-flag and read-only configuration helpers.

Flags are read on every call so tests and deployments can toggle them through
environment variables without rebuilding the app. Optional Flask config keys
(``INLINE_EDITING_ENABLED`` and ``READ_ONLY_MODE``) take precedence when set.
"""

import os

from flask import current_app, has_app_context

_TRUE_VALUES = {"1", "true", "yes", "on"}
_FALSE_VALUES = {"0", "false", "no", "off"}


def _parse_bool(raw, default):
    if raw is None:
        return default
    if isinstance(raw, bool):
        return raw
    normalized = str(raw).strip().lower()
    if not normalized:
        return default
    if normalized in _TRUE_VALUES:
        return True
    if normalized in _FALSE_VALUES:
        return False
    return default


def _config_or_env_bool(config_key, env_names, default):
    if has_app_context():
        configured = current_app.config.get(config_key)
        if configured is not None:
            return _parse_bool(configured, default)
    for name in env_names:
        if name in os.environ:
            return _parse_bool(os.environ.get(name), default)
    return default


def inline_editing_enabled():
    """Return whether the inline editing feature flag is enabled."""
    return _config_or_env_bool(
        "INLINE_EDITING_ENABLED",
        ("SCOUT_INLINE_EDITING_ENABLED", "INLINE_EDITING_ENABLED"),
        True,
    )


def read_only_mode():
    """Return whether Scout is in read-only mode."""
    return _config_or_env_bool(
        "READ_ONLY_MODE",
        ("SCOUT_READ_ONLY", "READ_ONLY_MODE", "READ_ONLY"),
        False,
    )


def inline_editing_available():
    """Return whether inline editing is both enabled and writable."""
    return inline_editing_enabled() and not read_only_mode()
