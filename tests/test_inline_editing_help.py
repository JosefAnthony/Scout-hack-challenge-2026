import pytest


@pytest.fixture
def client(temp_db):
    import app as flask_app

    flask_app.app.config["TESTING"] = True
    with flask_app.app.test_client() as test_client:
        yield test_client


def test_inline_editing_help_page(client):
    response = client.get("/help/inline-editing")

    assert response.status_code == 200

    page = response.get_data(as_text=True)
    assert "How to edit Scout tasks" in page
    assert "Open in Wikidata" in page
    assert "Supported task types" in page
    assert "Sources and references" in page
    assert "Edit conflicts and tasks already fixed" in page
    assert "Scout currently does not provide an inline editor" in page
    assert "Inline editing and Open in Wikidata" in page