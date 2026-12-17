from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
INDEX_TEMPLATE = ROOT / "templates" / "index.html"
STYLE_SHEET = ROOT / "static" / "style.css"


@pytest.fixture
def client(temp_db):
    import app as flask_app

    flask_app.app.config["TESTING"] = True
    with flask_app.app.test_client() as c:
        yield c


def test_index_template_contains_focusable_skip_link_target():
    template = INDEX_TEMPLATE.read_text(encoding="utf-8")

    assert '<a class="skip-link" href="#main-content">Skip to content</a>' in template
    assert '<main id="main-content" tabindex="-1">' in template
    assert "style.css?v=23" in template


def test_skip_link_is_visible_when_focused():
    css = STYLE_SHEET.read_text(encoding="utf-8")

    assert ".skip-link {" in css
    assert "top: -60px" in css
    assert ".skip-link:focus," in css
    assert "top: 0" in css


def test_home_page_renders_skip_link(client):
    body = client.get("/").get_data(as_text=True)

    assert 'class="skip-link" href="#main-content"' in body
    assert 'id="main-content" tabindex="-1"' in body
