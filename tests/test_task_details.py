import pytest

from services.i18n import COOKIE_NAME
from services.task_details import build_task_detail


@pytest.fixture
def client(temp_db):
    import app as flask_app
    flask_app.app.config["TESTING"] = True
    with flask_app.app.test_client() as c:
        yield c


def test_build_task_detail_includes_catalog_guidance():
    task = build_task_detail(
        "Q42",
        "missing_birthdate",
        label="  Example   Editor ",
        country=" Nigeria ",
        topic="musicians",
    )

    assert task["qid"] == "Q42"
    assert task["label"] == "Example Editor"
    assert task["country"] == "Nigeria"
    assert task["topic"] == "Musicians"
    assert task["property"] == "Date of Birth (P569)"
    assert task["message"] == "Missing date of birth"
    assert task["action"]
    assert task["hint"]
    assert task["wikidata_url"] == "https://www.wikidata.org/wiki/Q42"


def test_build_task_detail_defaults_label_to_qid():
    task = build_task_detail("Q42", "missing_birthdate")

    assert task["label"] == "Q42"
    assert task["country"] is None
    assert task["topic"] is None


@pytest.mark.parametrize(
    "args",
    [
        ("not-a-qid", "missing_birthdate"),
        ("Q42", "unknown_task_type"),
        ("Q42", "missing_genre", None, None, "writers"),
        ("Q42", "missing_birthdate", "x" * 251),
        ("Q42", "missing_birthdate", None, "x" * 121),
        ("Q42", "missing_birthdate", None, None, "x" * 51),
    ],
)
def test_build_task_detail_rejects_invalid_input(args):
    with pytest.raises(ValueError):
        build_task_detail(*args)


def test_task_detail_shows_catalog_guidance_and_wikidata_link(client):
    response = client.get(
        "/tasks/Q42/missing_birthdate"
        "?label=Example%20Editor&country=Nigeria&topic=musicians"
    )

    assert response.status_code == 200
    body = response.get_data(as_text=True)
    assert "Example Editor" in body
    assert "Q42" in body
    assert "Missing information" in body
    assert "Date of Birth (P569)" in body
    assert "https://www.wikidata.org/wiki/Q42" in body
    assert "Open and edit this item on Wikidata" in body
    assert "Nigeria" in body
    assert "Musicians" in body
    assert "How to improve this item" in body
    assert "Beginner" in body


@pytest.mark.parametrize(
    "path",
    [
        "/tasks/not-a-qid/missing_birthdate",
        "/tasks/Q42/unknown_task_type",
        "/tasks/Q42/missing_genre?topic=writers",
    ],
)
def test_invalid_task_detail_identifiers_and_topics_are_404(client, path):
    assert client.get(path).status_code == 404


def test_task_detail_escapes_query_parameter_label(client):
    response = client.get(
        "/tasks/Q42/missing_birthdate?label=%3Cimg%20src%3Dx%3E"
    )

    assert response.status_code == 200
    assert b"&lt;img src=x&gt;" in response.data
    assert b"<img src=x>" not in response.data


def test_task_detail_follows_the_interface_language(client):
    client.set_cookie(COOKIE_NAME, "fr")
    response = client.get("/tasks/Q42/missing_birthdate?label=Exemple")

    assert response.status_code == 200
    body = response.get_data(as_text=True)
    assert 'lang="fr"' in body
    assert "Informations manquantes" in body
    assert "Comment améliorer cet élément" in body
    assert "Retour à la recherche de tâches" in body
    assert "Missing information" not in body


def test_task_cards_link_to_the_detail_page(client):
    finder = client.get("/").get_data(as_text=True)
    assert "taskDetailUrl(task)" in finder
    assert "/tasks/${encodeURIComponent(task.qid)}" in finder
    assert (
        'href="${esc(taskDetailUrl(task))}" data-scout-qid="${esc(task.qid)}"'
        in finder
    )

    campaigns = client.get("/campaigns").get_data(as_text=True)
    assert "taskDetailUrl(task)" in campaigns
    assert (
        'href="${escapeHtml(taskDetailUrl(task))}"'
        ' data-scout-qid="${escapeHtml(task.qid)}"'
        in campaigns
    )

    published = client.get("/api/tasks/campaigns").get_json()
    assert published
    detail = client.get(f"/campaigns/{published[0]['id']}").get_data(as_text=True)
    assert "taskDetailUrl(task)" in detail
    assert (
        'href="${escapeHtml(taskDetailUrl(task))}"'
        ' data-scout-qid="${escapeHtml(task.qid)}"'
        in detail
    )
