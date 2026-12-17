import json
import logging
from pathlib import Path

import pytest
import requests

from utils import fetcher
from utils.fetcher import FetchError, run_query, _classify_status, _classify_exception

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "wdqs"


def load_fixture(name):
    return (FIXTURE_DIR / name).read_text(encoding="utf-8")


class FakeResponse:
    def __init__(self, status_code=200, json_data=None, text=""):
        self.status_code = status_code
        self._json = json_data
        self.text = text

    def json(self):
        if self._json is not None:
            return self._json
        if self.text:
            return json.loads(self.text)
        raise ValueError("No JSON")


def wdqs_result(bindings):
    return {"results": {"bindings": bindings}}


def test_run_query_success(monkeypatch):
    fixture = json.loads(load_fixture("successful_query.json"))

    monkeypatch.setattr(
        fetcher.requests,
        "get",
        lambda *a, **k: FakeResponse(json_data=fixture),
    )

    assert run_query("SELECT 1") == fixture["results"]["bindings"]


def test_run_query_empty_result_is_valid(monkeypatch):
    fixture = json.loads(load_fixture("empty_query.json"))

    monkeypatch.setattr(
        fetcher.requests,
        "get",
        lambda *a, **k: FakeResponse(json_data=fixture),
    )

    assert run_query("SELECT 1") == []


def test_run_query_malformed_json_raises(monkeypatch):
    fixture = load_fixture("malformed_response.json")

    monkeypatch.setattr(
        fetcher.requests,
        "get",
        lambda *a, **k: FakeResponse(text=fixture),
    )

    with pytest.raises(FetchError, match="Malformed JSON"):
        run_query("SELECT 1")


def test_wdqs_fixtures_cover_success_empty_and_malformed_responses():
    successful = json.loads(load_fixture("successful_query.json"))
    empty = json.loads(load_fixture("empty_query.json"))

    assert len(successful["results"]["bindings"]) == 2
    assert empty["results"]["bindings"] == []
    with pytest.raises(json.JSONDecodeError):
        json.loads(load_fixture("malformed_response.json"))


def test_run_query_unexpected_shape_raises(monkeypatch):

    monkeypatch.setattr(fetcher.requests, "get",
                        lambda *a, **k: FakeResponse(json_data={"unexpected": True}))

    with pytest.raises(FetchError, match="Unexpected WDQS response"):
        run_query("SELECT 1")


def test_run_query_retries_on_rate_limit(monkeypatch):

    responses = [FakeResponse(status_code=429), FakeResponse(json_data=wdqs_result([]))]
    monkeypatch.setattr(fetcher.requests, "get", lambda *a, **k: responses.pop(0))
    monkeypatch.setattr(fetcher.time, "sleep", lambda s: None)

    assert run_query("SELECT 1") == []


def test_run_query_permanent_error_raises_immediately(monkeypatch):

    monkeypatch.setattr(fetcher.requests, "get",
                        lambda *a, **k: FakeResponse(status_code=400, text="bad query"))

    with pytest.raises(FetchError, match="SPARQL error 400"):
        run_query("SELECT 1")


def test_run_query_all_retries_failed(monkeypatch):

    def failing(*args, **kwargs):
        raise requests.ConnectionError("no network")

    monkeypatch.setattr(fetcher.requests, "get", failing)
    monkeypatch.setattr(fetcher.time, "sleep", lambda s: None)

    with pytest.raises(FetchError, match="All retries failed"):
        run_query("SELECT 1")


def test_run_query_empty_query_string_raises():
    with pytest.raises(FetchError, match="Empty SPARQL"):
        run_query("   ")


def test_classify_status_success():
    assert _classify_status(200) == "success"


def test_classify_status_rate_limited():
    assert _classify_status(429) == "rate_limited"


def test_classify_status_server_error():
    assert _classify_status(500) == "server_error"
    assert _classify_status(502) == "server_error"
    assert _classify_status(503) == "server_error"
    assert _classify_status(504) == "server_error"


def test_classify_status_client_error():
    assert _classify_status(400) == "client_error"
    assert _classify_status(404) == "client_error"


def test_classify_exception_timeout():
    assert _classify_exception(requests.Timeout()) == "timeout"


def test_classify_exception_connection_error():
    assert _classify_exception(requests.ConnectionError()) == "connection_error"


def test_classify_exception_generic():
    assert _classify_exception(requests.RequestException()) == "request_exception"


def test_run_query_logs_success_telemetry(monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="utils.fetcher")

    monkeypatch.setattr(fetcher.requests, "get",
                        lambda *a, **k: FakeResponse(json_data=wdqs_result([{"item": {"value": "x"}}])))
    monkeypatch.setattr(fetcher.time, "sleep", lambda s: None)

    run_query("SELECT 1")

    telemetry_logs = [r for r in caplog.records if r.msg.startswith("wdqs_telemetry")]
    assert len(telemetry_logs) == 1
    log = telemetry_logs[0]
    formatted = log.getMessage()
    assert "attempt=1" in formatted
    assert "retries=2" in formatted
    assert "status_class=success" in formatted
    assert "status_code=200" in formatted
    assert "elapsed_ms=" in formatted
    assert "final=True" in formatted


def test_run_query_logs_rate_limit_telemetry(monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="utils.fetcher")

    responses = [FakeResponse(status_code=429), FakeResponse(json_data=wdqs_result([]))]
    monkeypatch.setattr(fetcher.requests, "get", lambda *a, **k: responses.pop(0))
    monkeypatch.setattr(fetcher.time, "sleep", lambda s: None)

    run_query("SELECT 1")

    telemetry_logs = [r for r in caplog.records if r.msg.startswith("wdqs_telemetry")]
    assert len(telemetry_logs) == 2
    # First attempt: rate_limited, not final
    first = telemetry_logs[0].getMessage()
    assert "status_class=rate_limited" in first
    assert "status_code=429" in first
    assert "final=False" in first
    # Second attempt: success, final
    second = telemetry_logs[1].getMessage()
    assert "status_class=success" in second
    assert "status_code=200" in second
    assert "final=True" in second


def test_run_query_logs_server_error_telemetry(monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="utils.fetcher")

    monkeypatch.setattr(fetcher.requests, "get",
                        lambda *a, **k: FakeResponse(status_code=500, text="internal error"))
    monkeypatch.setattr(fetcher.time, "sleep", lambda s: None)

    with pytest.raises(FetchError):
        run_query("SELECT 1")

    telemetry_logs = [r for r in caplog.records if r.msg.startswith("wdqs_telemetry")]
    assert len(telemetry_logs) == 1
    formatted = telemetry_logs[0].getMessage()
    assert "status_class=server_error" in formatted
    assert "status_code=500" in formatted
    assert "final=True" in formatted


def test_run_query_logs_timeout_telemetry(monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="utils.fetcher")

    def timeout_exc(*args, **kwargs):
        raise requests.Timeout("request timed out")

    monkeypatch.setattr(fetcher.requests, "get", timeout_exc)
    monkeypatch.setattr(fetcher.time, "sleep", lambda s: None)

    with pytest.raises(FetchError, match="All retries failed"):
        run_query("SELECT 1")

    telemetry_logs = [r for r in caplog.records if r.msg.startswith("wdqs_telemetry")]
    # Two attempts (timeout) + final all_retries_failed = 3
    assert len(telemetry_logs) == 3
    first = telemetry_logs[0].getMessage()
    assert "status_class=timeout" in first
    assert "status_code=None" in first
    assert "final=False" in first
    second = telemetry_logs[1].getMessage()
    assert "status_class=timeout" in second
    assert "final=False" in second
    third = telemetry_logs[2].getMessage()
    assert "status_class=all_retries_failed" in third
    assert "final=True" in third


def test_run_query_logs_connection_error_telemetry(monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="utils.fetcher")

    def conn_exc(*args, **kwargs):
        raise requests.ConnectionError("connection refused")

    monkeypatch.setattr(fetcher.requests, "get", conn_exc)
    monkeypatch.setattr(fetcher.time, "sleep", lambda s: None)

    with pytest.raises(FetchError, match="All retries failed"):
        run_query("SELECT 1")

    telemetry_logs = [r for r in caplog.records if r.msg.startswith("wdqs_telemetry")]
    # Two attempts (connection_error) + final all_retries_failed = 3
    assert len(telemetry_logs) == 3
    first = telemetry_logs[0].getMessage()
    assert "status_class=connection_error" in first
    assert "final=False" in first
    second = telemetry_logs[1].getMessage()
    assert "status_class=connection_error" in second
    assert "final=False" in second
    third = telemetry_logs[2].getMessage()
    assert "status_class=all_retries_failed" in third
    assert "final=True" in third


def test_run_query_logs_transient_server_error_telemetry(monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="utils.fetcher")

    responses = [
        FakeResponse(status_code=503),
        FakeResponse(json_data=wdqs_result([])),
    ]
    monkeypatch.setattr(fetcher.requests, "get", lambda *a, **k: responses.pop(0))
    monkeypatch.setattr(fetcher.time, "sleep", lambda s: None)

    run_query("SELECT 1")

    telemetry_logs = [r for r in caplog.records if r.msg.startswith("wdqs_telemetry")]
    assert len(telemetry_logs) == 2
    first = telemetry_logs[0].getMessage()
    assert "status_class=server_error" in first
    assert "status_code=503" in first
    assert "final=False" in first
    second = telemetry_logs[1].getMessage()
    assert "status_class=success" in second
    assert "status_code=200" in second


def test_run_query_logs_client_error_telemetry(monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="utils.fetcher")
    monkeypatch.setattr(
        fetcher.requests,
        "get",
        lambda *a, **k: FakeResponse(status_code=400, text="bad query"),
    )

    with pytest.raises(FetchError, match="SPARQL error 400"):
        run_query("SELECT 1")

    telemetry_logs = [r for r in caplog.records if r.msg.startswith("wdqs_telemetry")]
    assert len(telemetry_logs) == 1
    formatted = telemetry_logs[0].getMessage()
    assert "status_class=client_error" in formatted
    assert "status_code=400" in formatted
    assert "final=True" in formatted


def test_run_query_telemetry_does_not_log_query_or_response_body(
    monkeypatch,
    caplog,
):
    caplog.set_level(logging.INFO, logger="utils.fetcher")
    query = "SELECT ?privateValue WHERE { BIND('do-not-log-query' AS ?privateValue) }"

    monkeypatch.setattr(
        fetcher.requests,
        "get",
        lambda *a, **k: FakeResponse(
            status_code=500,
            text="do-not-log-response-body",
        ),
    )
    monkeypatch.setattr(fetcher.time, "sleep", lambda s: None)

    with pytest.raises(FetchError):
        run_query(query)

    formatted = "\n".join(record.getMessage() for record in caplog.records)
    assert "do-not-log-query" not in formatted
    assert "do-not-log-response-body" not in formatted
    assert "wdqs_telemetry" in formatted


def test_run_query_uses_env_timeout(monkeypatch):
    monkeypatch.setenv(fetcher.WDQS_TIMEOUT_ENV, "15")
    captured = {}

    def mock_get(*args, **kwargs):
        captured["timeout"] = kwargs.get("timeout")
        return FakeResponse(json_data=wdqs_result([]))

    monkeypatch.setattr(fetcher.requests, "get", mock_get)
    monkeypatch.setattr(fetcher.time, "sleep", lambda s: None)
    run_query("SELECT 1")
    assert captured["timeout"] == 15.0


def test_run_query_env_timeout_invalid_falls_back(monkeypatch):
    monkeypatch.setenv(fetcher.WDQS_TIMEOUT_ENV, "not-a-number")
    captured = {}

    def mock_get(*args, **kwargs):
        captured["timeout"] = kwargs.get("timeout")
        return FakeResponse(json_data=wdqs_result([]))

    monkeypatch.setattr(fetcher.requests, "get", mock_get)
    monkeypatch.setattr(fetcher.time, "sleep", lambda s: None)
    run_query("SELECT 1")
    assert captured["timeout"] == fetcher.DEFAULT_QUERY_TIMEOUT_SECONDS


def test_run_query_env_timeout_zero_falls_back(monkeypatch):
    monkeypatch.setenv(fetcher.WDQS_TIMEOUT_ENV, "0")
    captured = {}

    def mock_get(*args, **kwargs):
        captured["timeout"] = kwargs.get("timeout")
        return FakeResponse(json_data=wdqs_result([]))

    monkeypatch.setattr(fetcher.requests, "get", mock_get)
    monkeypatch.setattr(fetcher.time, "sleep", lambda s: None)
    run_query("SELECT 1")
    assert captured["timeout"] == fetcher.DEFAULT_QUERY_TIMEOUT_SECONDS
