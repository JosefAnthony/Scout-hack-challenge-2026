import pytest
from flask import Flask

from services.feature_flags import (
    _parse_bool,
    inline_editing_available,
    inline_editing_enabled,
    read_only_mode,
)


@pytest.fixture
def flag_app(monkeypatch):
    app = Flask(__name__)
    app.config["INLINE_EDITING_ENABLED"] = None
    app.config["READ_ONLY_MODE"] = None
    monkeypatch.delenv("SCOUT_INLINE_EDITING_ENABLED", raising=False)
    monkeypatch.delenv("INLINE_EDITING_ENABLED", raising=False)
    monkeypatch.delenv("SCOUT_READ_ONLY", raising=False)
    monkeypatch.delenv("READ_ONLY_MODE", raising=False)
    monkeypatch.delenv("READ_ONLY", raising=False)
    with app.app_context():
        yield app


@pytest.mark.parametrize("raw, default, expected", [
    (True, False, True),
    (False, True, False),
    ("1", False, True),
    ("yes", False, True),
    (" ON ", False, True),
    ("0", True, False),
    ("false", True, False),
    ("off", True, False),
    ("", True, True),
    ("unexpected", True, True),
])
def test_boolean_configuration_parsing(raw, default, expected):
    assert _parse_bool(raw, default) is expected


def test_inline_editing_environment_flag_controls_enabled_state(
    flag_app,
    monkeypatch,
):
    monkeypatch.setenv("SCOUT_INLINE_EDITING_ENABLED", "off")
    assert inline_editing_enabled() is False

    monkeypatch.setenv("SCOUT_INLINE_EDITING_ENABLED", "on")
    assert inline_editing_enabled() is True


def test_legacy_inline_editing_environment_name_is_supported(
    flag_app,
    monkeypatch,
):
    monkeypatch.setenv("INLINE_EDITING_ENABLED", "no")
    assert inline_editing_enabled() is False


def test_flask_config_overrides_environment(flag_app, monkeypatch):
    monkeypatch.setenv("SCOUT_INLINE_EDITING_ENABLED", "0")

    flag_app.config["INLINE_EDITING_ENABLED"] = "yes"
    assert inline_editing_enabled() is True

    flag_app.config["INLINE_EDITING_ENABLED"] = False
    assert inline_editing_enabled() is False


def test_read_only_mode_blocks_availability_even_when_editing_is_enabled(flag_app):
    flag_app.config["INLINE_EDITING_ENABLED"] = True
    flag_app.config["READ_ONLY_MODE"] = "on"

    assert read_only_mode() is True
    assert inline_editing_enabled() is True
    assert inline_editing_available() is False
