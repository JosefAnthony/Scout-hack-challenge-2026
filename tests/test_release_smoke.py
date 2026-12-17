import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SMOKE_SCRIPT = ROOT / "tests" / "release_smoke.py"


def test_release_smoke_script_passes_with_clean_temp_database():
    repo_db = ROOT / "data" / "tasks.db"
    repo_db_before = repo_db.read_bytes() if repo_db.exists() else None

    result = subprocess.run(
        [sys.executable, str(SMOKE_SCRIPT)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert "PASS: schema initialization" in result.stdout
    assert "PASS: home page rendering" in result.stdout
    assert "PASS: country listing" in result.stdout
    assert "PASS: mocked task request" in result.stdout
    assert "Release smoke checks passed." in result.stdout

    repo_db_after = repo_db.read_bytes() if repo_db.exists() else None
    assert repo_db_after == repo_db_before


def test_release_smoke_script_exits_non_zero_on_failure():
    # Force the mocked task request to fail and check the CLI exit status.
    code = f"""
import importlib.util
import sys

spec = importlib.util.spec_from_file_location(
    "release_smoke", {str(SMOKE_SCRIPT)!r}
)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def broken_requests_get(*args, **kwargs):
    raise AssertionError("simulated failure")


module._mock_requests_get = broken_requests_get
sys.exit(module.main())
"""
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )

    assert result.returncode != 0
    assert "FAIL: release smoke check failed" in result.stderr
