"""Deterministic local mock for Wikidata Query Service and wbgetentities.

This module is test-only support code. It starts a small HTTP server that serves
fixtures from ``tests/fixtures/mock_wikidata.json``:

* ``GET /sparql?query=...`` returns a WDQS ``results.bindings`` response.
* ``GET /w/api.php?action=wbgetentities&ids=...`` returns entity claims, labels,
  and descriptions for the requested IDs; unknown IDs are returned as missing.

Integration tests point :mod:`utils.fetcher` and :mod:`utils.wikidata_api` at
the local URLs with ``SCOUT_WDQS_URL`` and ``SCOUT_WIKIDATA_API_URL``. The
server can also be run directly for manual offline exploration::

    python tests/mock_wikidata.py --port 8765
"""

from __future__ import annotations

import argparse
import copy
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

DEFAULT_FIXTURE_PATH = (
    Path(__file__).resolve().parent / "fixtures" / "mock_wikidata.json"
)


class _MockHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class _MockWikidataHandler(BaseHTTPRequestHandler):
    server_version = "ScoutMockWikidata/1.0"

    def log_message(self, format, *args):  # noqa: A002 - stdlib signature
        """Keep test output quiet."""

    def _send_json(self, status, payload):
        body = json.dumps(payload, sort_keys=True).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urlparse(self.path)
        params = parse_qs(parsed.query)
        service = self.server.service

        if parsed.path == "/health":
            self._send_json(200, {"status": "ok"})
            return

        if parsed.path == "/sparql":
            query = (params.get("query") or [""])[0]
            if not query.strip():
                self._send_json(400, {"error": "Missing SPARQL query"})
                return
            service.record({"endpoint": "wdqs", "query": query})
            self._send_json(200, {
                "head": {"vars": ["item", "topicName", "taskType"]},
                "results": {"bindings": service.bindings_for(query)},
            })
            return

        if parsed.path == "/w/api.php":
            action = (params.get("action") or [""])[0]
            if action != "wbgetentities":
                self._send_json(400, {
                    "error": f"Unsupported action: {action or '(missing)'}",
                })
                return
            ids = [
                qid
                for qid in (params.get("ids") or [""])[0].split("|")
                if qid
            ]
            props = (params.get("props") or [""])[0]
            service.record({"endpoint": "wbgetentities", "ids": ids, "props": props})
            self._send_json(200, {"entities": service.entities_for(ids)})
            return

        self._send_json(404, {"error": "Not found"})


class MockWikidataService:
    """Thread-backed local HTTP server serving deterministic Wikidata fixtures."""

    def __init__(
        self,
        host="127.0.0.1",
        port=0,
        fixture_path=DEFAULT_FIXTURE_PATH,
    ):
        self.host = host
        self._requested_port = port
        self.fixture_path = Path(fixture_path)
        self.fixtures = json.loads(
            self.fixture_path.read_text(encoding="utf-8")
        )
        self._requests = []
        self._lock = threading.Lock()
        self._server = None
        self._thread = None

    def start(self):
        if self._server is not None:
            return self

        server = _MockHTTPServer(
            (self.host, self._requested_port),
            _MockWikidataHandler,
        )
        server.service = self
        self._server = server
        self._thread = threading.Thread(
            target=server.serve_forever,
            name="mock-wikidata-service",
            daemon=True,
        )
        self._thread.start()
        return self

    def stop(self):
        server, thread = self._server, self._thread
        self._server = None
        self._thread = None
        if server is not None:
            server.shutdown()
            server.server_close()
        if thread is not None:
            thread.join(timeout=5)

    def __enter__(self):
        return self.start()

    def __exit__(self, exc_type, exc, traceback):
        self.stop()
        return False

    @property
    def port(self):
        if self._server is None:
            raise RuntimeError("Mock Wikidata service has not been started")
        return self._server.server_address[1]

    @property
    def base_url(self):
        return f"http://{self.host}:{self.port}"

    @property
    def wdqs_url(self):
        return f"{self.base_url}/sparql"

    @property
    def wikidata_api_url(self):
        return f"{self.base_url}/w/api.php"

    def env_overrides(self):
        return {
            "SCOUT_WDQS_URL": self.wdqs_url,
            "SCOUT_WIKIDATA_API_URL": self.wikidata_api_url,
        }

    def record(self, entry):
        with self._lock:
            self._requests.append(copy.deepcopy(entry))

    @property
    def requests(self):
        with self._lock:
            return copy.deepcopy(self._requests)

    def clear_requests(self):
        with self._lock:
            self._requests.clear()

    def bindings_for(self, query):
        for fixture in self.fixtures.get("wdqs", []):
            if all(
                fragment in query
                for fragment in fixture.get("contains", [])
            ):
                return copy.deepcopy(fixture.get("bindings", []))
        return []

    def entities_for(self, qids):
        fixtures = self.fixtures.get("entities", {})
        entities = {}
        for qid in qids:
            if qid in fixtures:
                entities[qid] = copy.deepcopy(fixtures[qid])
            else:
                entities[qid] = {"id": qid, "missing": ""}
        return entities


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Run the local mock Wikidata WDQS/wbgetentities service.",
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument(
        "--fixtures",
        default=str(DEFAULT_FIXTURE_PATH),
        help="Path to the deterministic fixture JSON file.",
    )
    args = parser.parse_args(argv)

    service = MockWikidataService(
        host=args.host,
        port=args.port,
        fixture_path=args.fixtures,
    ).start()
    print(f"Mock Wikidata service listening on {service.base_url}", flush=True)
    print(f"SCOUT_WDQS_URL={service.wdqs_url}", flush=True)
    print(
        f"SCOUT_WIKIDATA_API_URL={service.wikidata_api_url}",
        flush=True,
    )
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass
    finally:
        service.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
