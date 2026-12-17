"""Deterministic local mock for Wikidata Query Service and the Wikidata API.

This module is test-only support code. It starts a small HTTP server that serves
fixtures from ``tests/fixtures/mock_wikidata.json``:

* ``GET /sparql?query=...`` returns a WDQS ``results.bindings`` response.
* ``GET /w/api.php?action=wbgetentities&ids=...`` returns entity claims, labels,
  descriptions and revision data; unknown IDs are returned as missing.
* ``GET /w/api.php?action=wbsearchentities&search=...`` searches entity labels
  and aliases.
* ``POST /w/api.php`` with ``action=wbeditentity`` applies an edit to an entity
  fixture. A stale ``baserevid`` is rejected as an edit conflict.

``fail_next`` makes the next matching request return a simulated error.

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

# name -> (HTTP status, JSON body)
ERRORS = {
    "conflict": (200, {"error": {"code": "editconflict", "info": "Edit conflict."}}),
    "api_error": (200, {"error": {"code": "internal_api_error", "info": "Simulated API error."}}),
    "http_500": (500, {"error": "Simulated server error"}),
    "http_503": (503, {"error": "Simulated service unavailable"}),
}


def _api_error(code, info):
    return {"error": {"code": code, "info": info}}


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

    def _send_simulated_error(self, action):
        error = self.server.service.pop_error(action)
        if error is None:
            return False
        self._send_json(*ERRORS[error])
        return True

    def do_POST(self):
        if urlparse(self.path).path != "/w/api.php":
            self._send_json(404, {"error": "Not found"})
            return
        length = int(self.headers.get("Content-Length") or 0)
        params = parse_qs(self.rfile.read(length).decode("utf-8"))

        def param(name):
            return (params.get(name) or [""])[0]

        service = self.server.service
        action = param("action")
        if action != "wbeditentity":
            self._send_json(400, {
                "error": f"Unsupported action: {action or '(missing)'}",
            })
            return
        # The token is checked for presence but never recorded.
        service.record({
            "endpoint": action,
            "id": param("id"),
            "data": param("data"),
            "baserevid": param("baserevid"),
        })
        if self._send_simulated_error(action):
            return
        if not param("token"):
            self._send_json(200, _api_error("notoken", "A token is required."))
            return
        self._send_json(200, service.apply_edit(
            param("id"), param("data"), param("baserevid"),
        ))

    def do_GET(self):
        parsed = urlparse(self.path)
        params = parse_qs(parsed.query)
        service = self.server.service

        def param(name, default=""):
            return (params.get(name) or [default])[0]

        if parsed.path == "/health":
            self._send_json(200, {"status": "ok"})
            return

        if parsed.path == "/sparql":
            query = param("query")
            if not query.strip():
                self._send_json(400, {"error": "Missing SPARQL query"})
                return
            service.record({"endpoint": "wdqs", "query": query})
            if self._send_simulated_error("sparql"):
                return
            self._send_json(200, {
                "head": {"vars": ["item", "topicName", "taskType"]},
                "results": {"bindings": service.bindings_for(query)},
            })
            return

        if parsed.path == "/w/api.php":
            action = param("action")
            if action == "wbgetentities":
                ids = [qid for qid in param("ids").split("|") if qid]
                service.record({"endpoint": action, "ids": ids})
                if self._send_simulated_error(action):
                    return
                self._send_json(200, {"entities": service.entities_for(ids)})
                return
            if action == "wbsearchentities":
                search = param("search").strip()
                language = param("language", "en")
                try:
                    limit = max(1, min(int(param("limit", "7")), 50))
                except ValueError:
                    limit = 7
                service.record({
                    "endpoint": action,
                    "search": search,
                    "language": language,
                })
                if self._send_simulated_error(action):
                    return
                if not search:
                    self._send_json(200, {"error": {
                        "code": "missingparam",
                        "info": "The search parameter must be set.",
                    }})
                    return
                self._send_json(200, {
                    "searchinfo": {"search": search},
                    "search": service.search(search, language, limit),
                    "success": 1,
                })
                return
            self._send_json(400, {
                "error": f"Unsupported action: {action or '(missing)'}",
            })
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
        self._errors = []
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

    def fail_next(self, action, error, times=1):
        """Fail the next ``times`` requests for ``action`` ("sparql" or API action)."""
        if error not in ERRORS:
            raise ValueError(f"Unknown error type: {error}")
        with self._lock:
            self._errors.extend([(action, error)] * times)

    def pop_error(self, action):
        with self._lock:
            for index, (wanted, error) in enumerate(self._errors):
                if wanted == action:
                    del self._errors[index]
                    return error
        return None

    def add_entity(self, entity):
        """Add or replace an entity fixture for one test."""
        with self._lock:
            self.fixtures.setdefault("entities", {})[entity["id"]] = copy.deepcopy(entity)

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

    def apply_edit(self, qid, data, baserevid=""):
        """Apply a wbeditentity payload and return the API response body.

        Supports ``labels``, ``descriptions`` and a list of ``claims``. A claim
        whose ``id`` matches an existing statement replaces it; any other claim
        is added.
        """
        try:
            changes = json.loads(data)
        except ValueError:
            return _api_error("invalid-json", "data is not valid JSON.")
        if not isinstance(changes, dict) or not changes:
            return _api_error("invalid-json", "data must be a non-empty object.")
        if set(changes) - {"labels", "descriptions", "claims"}:
            return _api_error("not-supported", "Unsupported key in data.")
        claims = changes.get("claims", [])
        if not isinstance(claims, list) or not all(
            isinstance(claim, dict)
            and isinstance(claim.get("mainsnak"), dict)
            and claim["mainsnak"].get("property")
            for claim in claims
        ):
            return _api_error("invalid-claim", "claims must be a list of statements.")

        with self._lock:
            entity = self.fixtures.get("entities", {}).get(qid)
            if entity is None:
                return _api_error("no-such-entity", f"Unknown entity: {qid}")
            revision = entity.get("lastrevid", 0)
            if baserevid and baserevid != str(revision):
                return _api_error("editconflict", "Edit conflict.")

            for key in ("labels", "descriptions"):
                entity.setdefault(key, {}).update(copy.deepcopy(changes.get(key, {})))
            for claim in claims:
                statements = entity.setdefault("claims", {}).setdefault(
                    claim["mainsnak"]["property"], [])
                for index, existing in enumerate(statements):
                    if claim.get("id") and existing.get("id") == claim["id"]:
                        statements[index] = copy.deepcopy(claim)
                        break
                else:
                    statements.append(copy.deepcopy(claim))
            entity["lastrevid"] = revision + 1
            return {"success": 1, "entity": copy.deepcopy(entity)}

    def search(self, term, language="en", limit=7):
        """Case-insensitive prefix search over labels and aliases."""
        needle = term.casefold()
        results = []
        for qid, entity in sorted(self.fixtures.get("entities", {}).items()):
            labels = entity.get("labels", {})
            label = (labels.get(language) or labels.get("en") or {}).get("value", "")
            aliases = [a.get("value", "") for a in entity.get("aliases", {}).get(language, [])]
            if not any(text.casefold().startswith(needle) for text in [label, *aliases] if text):
                continue
            descriptions = entity.get("descriptions", {})
            description = (
                descriptions.get(language) or descriptions.get("en") or {}
            ).get("value", "")
            results.append({"id": qid, "label": label, "description": description})
        return results[:limit]


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Run the local mock Wikidata WDQS/API service.",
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
