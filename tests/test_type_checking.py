import configparser
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
MYPY_CONFIG = ROOT / "mypy.ini"

TYPED_SCOPE = {
    "routes/task_detail.py",
    "routes/tasks.py",
    "services/task_details.py",
    "services/task_types.py",
}


def test_mypy_config_covers_the_route_and_service_boundaries():
    parser = configparser.ConfigParser()
    parser.read(MYPY_CONFIG, encoding="utf-8")

    configured = {
        item.strip()
        for item in parser["mypy"]["files"].split(",")
        if item.strip()
    }

    assert configured == TYPED_SCOPE


def test_mypy_config_does_not_require_third_party_stubs():
    parser = configparser.ConfigParser()
    parser.read(MYPY_CONFIG, encoding="utf-8")

    assert parser["mypy"].getboolean("ignore_missing_imports")
    assert parser["mypy"].getboolean("check_untyped_defs")


def test_mypy_is_a_development_dependency():
    requirements = (ROOT / "requirements-dev.txt").read_text(encoding="utf-8")

    assert any(
        line.strip().startswith("mypy")
        for line in requirements.splitlines()
    )


def test_configured_scope_type_checks_cleanly():
    pytest.importorskip("mypy")
    result = subprocess.run(
        [sys.executable, "-m", "mypy"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr
