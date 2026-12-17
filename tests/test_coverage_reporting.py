import configparser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PYTEST_CONFIG = ROOT / "pytest.ini"
COVERAGE_CONFIG = ROOT / ".coveragerc"
REQUIREMENTS_DEV = ROOT / "requirements-dev.txt"
README = ROOT / "README.md"


def config_section(path, section):
    parser = configparser.ConfigParser()
    parser.read(path, encoding="utf-8")
    return parser[section]


def test_pytest_config_enables_coverage_for_application_modules():
    addopts = config_section(PYTEST_CONFIG, "pytest").get("addopts", "")

    assert "--cov=." in addopts


def test_pytest_config_publishes_readable_terminal_summary():
    addopts = config_section(PYTEST_CONFIG, "pytest").get("addopts", "")

    assert "--cov-report=term-missing" in addopts


def test_coverage_config_shows_missing_lines():
    report = config_section(COVERAGE_CONFIG, "report")

    assert report.getboolean("show_missing")
    assert not report.getboolean("skip_covered")


def test_coverage_config_excludes_virtualenv_tests_and_generated_files():
    omitted = config_section(COVERAGE_CONFIG, "run").get("omit", "")

    for pattern in (
        "venv/*",
        "*/site-packages/*",
        "tests/*",
        "__pycache__/*",
        ".pytest_cache/*",
        ".mypy_cache/*",
        "htmlcov/*",
        "coverage.xml",
        ".coverage",
        "*/generated/*",
    ):
        assert pattern in omitted


def test_coverage_baseline_is_non_zero():
    addopts = config_section(PYTEST_CONFIG, "pytest").get("addopts", "")
    report = config_section(COVERAGE_CONFIG, "report")

    assert "--cov-fail-under=1" in addopts
    assert report.getint("fail_under") >= 1


def test_coverage_tools_are_development_dependencies():
    requirements = REQUIREMENTS_DEV.read_text(encoding="utf-8")

    assert any(line.strip().startswith("pytest==") for line in requirements.splitlines())
    assert any(
        line.strip().startswith("pytest-cov==") for line in requirements.splitlines()
    )


def test_readme_documents_coverage_setup_and_verification_commands():
    readme = README.read_text(encoding="utf-8")
    section = readme.split("## Coverage reporting", 1)[1].split("\n## ", 1)[0]

    assert "python -m venv venv" in section
    assert "pip install -r requirements.txt -r requirements-dev.txt" in section
    assert "python -m pytest tests/test_fetcher.py tests/test_discover_tasks.py" in section
    assert "python -m pytest" in section
    assert "term-missing" in section
    assert "non-zero" in section
