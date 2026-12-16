import pytest

from database.seed_campaigns import seed_campaigns
from services import campaigns as campaign_service
from services import task_search
from services.sparql_builder import build_query
from utils.fetcher import FetchError


def make_task(qid="Q1", task_type="missing_birthdate", difficulty="beginner"):
    return {
        "qid": qid,
        "label": f"Example {qid}",
        "country": "Nigeria",
        "topic": "musicians",
        "taskType": task_type,
        "message": "Missing data",
        "action": "Add a sourced value",
        "property": "Date of Birth (P569)",
        "wikidataUrl": f"http://www.wikidata.org/entity/{qid}",
        "difficulty": difficulty,
        "hint": "Use a reliable source.",
        "fetchedAt": None,
    }


def campaign_configuration(**overrides):
    values = {
        "name": "Preview Campaign",
        "description": "A valid campaign configuration for preview tests.",
        "country": "Nigeria",
        "geographic_scope": "Nigeria",
        "topic": "musicians",
        "task_types": ["missing_birthdate"],
    }
    values.update(overrides)
    return values


def test_preview_uses_shared_search_and_caps_task_types(temp_db, monkeypatch):
    calls = []

    def fake_search(resolved, topic, task_type, limit):
        calls.append((resolved["qid"], topic, task_type, limit))
        if task_type == "missing_birthdate":
            return [make_task("Q1", task_type), make_task("Q1", task_type)]
        if task_type == "missing_genre":
            return [
                make_task("Q2", task_type),
                make_task("Q3", task_type),
                make_task("Q4", task_type),
            ]
        return [make_task("Q5", task_type)]

    monkeypatch.setattr(campaign_service, "search_tasks", fake_search)

    result = campaign_service.preview_campaign_tasks(
        campaign_configuration(
            task_types=["missing_birthdate", "missing_genre", "missing_description"]
        ),
        limit=50,
    )

    assert result["status"] == "ready"
    assert [task["qid"] for task in result["tasks"]] == [
        "Q1",
        "Q2",
        "Q3",
        "Q4",
        "Q5",
    ]
    assert len(result["tasks"]) == campaign_service.MAX_CAMPAIGN_TASK_PREVIEW
    assert calls == [
        ("Q1033", "musicians", "missing_birthdate", 5),
        ("Q1033", "musicians", "missing_genre", 4),
        ("Q1033", "musicians", "missing_description", 1),
    ]


def test_preview_honors_smaller_limit_and_keeps_distinct_task_types(
    temp_db,
    monkeypatch,
):
    calls = []

    def fake_search(resolved, topic, task_type, limit):
        calls.append(limit)
        return [make_task("Q1", task_type)]

    monkeypatch.setattr(campaign_service, "search_tasks", fake_search)

    result = campaign_service.preview_campaign_tasks(
        campaign_configuration(
            task_types=["missing_birthdate", "missing_genre"]
        ),
        limit=2,
    )

    assert result["status"] == "ready"
    assert [(task["qid"], task["taskType"]) for task in result["tasks"]] == [
        ("Q1", "missing_birthdate"),
        ("Q1", "missing_genre"),
    ]
    assert calls == [2, 1]


def test_preview_returns_useful_empty_state(temp_db, monkeypatch):
    monkeypatch.setattr(campaign_service, "search_tasks", lambda *args: [])

    result = campaign_service.preview_campaign_tasks(campaign_configuration())

    assert result["status"] == "empty"
    assert result["tasks"] == []
    assert "No open tasks" in result["message"]


def test_preview_returns_useful_error_state_for_wikidata_failure(
    temp_db,
    monkeypatch,
):
    def failing_search(*args):
        raise FetchError("WDQS down")

    monkeypatch.setattr(campaign_service, "search_tasks", failing_search)

    result = campaign_service.preview_campaign_tasks(campaign_configuration())

    assert result["status"] == "error"
    assert result["tasks"] == []
    assert "unavailable" in result["message"]


@pytest.mark.parametrize("limit", [0, -1, True, "5", None])
def test_preview_rejects_invalid_limits(temp_db, limit):
    with pytest.raises(ValueError, match="positive integer"):
        campaign_service.preview_campaign_tasks(
            campaign_configuration(),
            limit=limit,
        )


def test_preview_rejects_invalid_configuration_before_querying(temp_db, monkeypatch):
    def fail_search(*args):
        raise AssertionError("invalid configuration must not query tasks")

    monkeypatch.setattr(campaign_service, "search_tasks", fail_search)

    with pytest.raises(ValueError, match="Scout recognizes"):
        campaign_service.preview_campaign_tasks(
            campaign_configuration(country="Not a real country")
        )


def test_preview_reuses_existing_query_builder_and_fetcher_seam(temp_db, monkeypatch):
    queries = []

    def fake_run_query(query):
        queries.append(query)
        return [
            {"item": {"value": "http://www.wikidata.org/entity/Q123"}},
        ]

    monkeypatch.setattr(task_search, "run_query", fake_run_query)
    monkeypatch.setattr(
        task_search,
        "filter_open_tasks",
        lambda tasks, memoized=False: (list(tasks), []),
    )

    result = campaign_service.preview_campaign_tasks(campaign_configuration())

    assert result["status"] == "ready"
    assert [task["qid"] for task in result["tasks"]] == ["Q123"]
    assert queries == [
        build_query(
            "Q1033",
            "musicians",
            "missing_birthdate",
            limit=campaign_service.MAX_CAMPAIGN_TASK_PREVIEW,
        )
    ]


@pytest.fixture
def client(temp_db, monkeypatch):
    monkeypatch.setenv("CAMPAIGN_MAINTAINERS", "Trusted Editor")
    seed_campaigns()
    import app as flask_app

    flask_app.app.config["TESTING"] = True
    with flask_app.app.test_client() as test_client:
        yield test_client


def sign_in(client, username="Trusted Editor"):
    with client.session_transaction() as session:
        session["user"] = {
            "username": username,
            "editcount": 10,
            "editcount_site": "wikidata",
        }


def csrf_token(client):
    client.get("/campaigns/manage/new")
    with client.session_transaction() as session:
        return session["campaign_manage_csrf"]


def preview_form(token, **overrides):
    values = {
        "csrf_token": token,
        "name": "Preview Campaign",
        "description": "A valid campaign configuration.",
        "country": "Nigeria",
        "geographic_scope": "Nigeria",
        "start_date": "",
        "end_date": "",
        "image_url": "",
        "topic": "musicians",
        "task_types": ["missing_birthdate"],
    }
    values.update(overrides)
    return values


def test_preview_endpoint_requires_campaign_maintainer(client):
    anonymous = client.post("/campaigns/manage/tasks-preview")
    assert anonymous.status_code == 302
    assert anonymous.headers["Location"].startswith("/auth/login")

    sign_in(client, "Regular Editor")
    assert client.post(
        "/campaigns/manage/tasks-preview"
    ).status_code == 403


def test_preview_endpoint_requires_csrf_token(client):
    sign_in(client)

    response = client.post(
        "/campaigns/manage/tasks-preview",
        data=preview_form(""),
    )

    assert response.status_code == 400


def test_preview_endpoint_returns_matching_task_examples(client, monkeypatch):
    sign_in(client)
    token = csrf_token(client)
    calls = []

    def fake_search(resolved, topic, task_type, limit):
        calls.append((resolved["name"], topic, task_type, limit))
        return [make_task("Q42", task_type)]

    monkeypatch.setattr(campaign_service, "search_tasks", fake_search)

    response = client.post(
        "/campaigns/manage/tasks-preview",
        data=preview_form(token),
    )
    body = response.get_json()

    assert response.status_code == 200
    assert body["status"] == "ready"
    assert body["message"] == "Showing 1 matching task examples."
    assert [task["qid"] for task in body["tasks"]] == ["Q42"]
    assert calls == [("Nigeria", "musicians", "missing_birthdate", 5)]


def test_preview_endpoint_returns_empty_and_error_states(client, monkeypatch):
    sign_in(client)
    token = csrf_token(client)

    monkeypatch.setattr(campaign_service, "search_tasks", lambda *args: [])
    empty = client.post(
        "/campaigns/manage/tasks-preview",
        data=preview_form(token),
    )
    assert empty.status_code == 200
    assert empty.get_json()["status"] == "empty"
    assert empty.get_json()["tasks"] == []

    def failing_search(*args):
        raise FetchError("WDQS down")

    monkeypatch.setattr(campaign_service, "search_tasks", failing_search)
    failed = client.post(
        "/campaigns/manage/tasks-preview",
        data=preview_form(token),
    )
    assert failed.status_code == 502
    assert failed.get_json()["status"] == "error"
    assert failed.get_json()["tasks"] == []


def test_preview_endpoint_reports_invalid_configuration_as_json(client, monkeypatch):
    sign_in(client)
    token = csrf_token(client)

    def fail_search(*args):
        raise AssertionError("invalid configuration must not query tasks")

    monkeypatch.setattr(campaign_service, "search_tasks", fail_search)
    response = client.post(
        "/campaigns/manage/tasks-preview",
        data=preview_form(token, country="Not a real country"),
    )

    assert response.status_code == 400
    assert response.is_json
    body = response.get_json()
    assert body["status"] == "error"
    assert body["tasks"] == []
    assert "Scout recognizes" in body["message"]


def test_campaign_forms_include_task_preview_controls(client):
    sign_in(client)

    for path in [
        "/campaigns/manage/new",
        "/campaigns/manage/nigerian_musicians/edit",
    ]:
        page = client.get(path)
        assert page.status_code == 200
        assert b"data-campaign-task-preview" in page.data
        assert b"data-campaign-task-preview-url" in page.data
        assert b"data-campaign-task-preview-results" in page.data
        assert b"/static/campaign-task-preview.js" in page.data
        assert b"Preview matching tasks" in page.data

    script = client.get("/static/campaign-task-preview.js")
    assert script.status_code == 200
    assert b"/campaigns/manage/tasks-preview" in script.data
