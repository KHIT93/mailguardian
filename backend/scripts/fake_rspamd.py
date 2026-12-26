"""A minimal fake Rspamd for local end-to-end runs.

Two workers, as on a real host: the normal worker on :11333 answers
``POST /checkv2`` with a clean scan so the release flow can run, and
the controller on :11334 answers the management surface — ``/ping``,
``/stat``, ``/actions``, ``/symbols``, ``/learnspam`` and ``/learnham``
— with the classic default thresholds. That keeps the whole console
quiet where no real Rspamd exists: the live thresholds the Score Ruler
fetches, the learn stats, and the dashboard's Rspamd probe all
succeed. The e2e browser test and smoke runs on dev machines use this;
the test suite fakes the client at the service layer instead.
Development tooling only.
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

# The classic Rspamd defaults — the same values the console's Score
# Ruler falls back to, so its marks land where the fake says they do.
ACTIONS = [
    {"action": "add header", "value": 6.0},
    {"action": "quarantine", "value": 9.0},
    {"action": "reject", "value": 15.0},
]

STAT = {
    "version": "fake-rspamd/1.0",
    "scanned": 0,
    "learned": 0,
    "actions": {},
    "statfiles": [
        {"symbol": "BAYES_SPAM", "revision": 0, "used": 0, "total": 0, "users": 0},
        {"symbol": "BAYES_HAM", "revision": 0, "used": 0, "total": 0, "users": 0},
    ],
}

SYMBOLS = [
    {
        "group": "fake",
        "rules": [
            {"symbol": "FAKE_SIGNAL", "weight": 1.2, "description": "The fake worker's one symbol"},
        ],
    },
]


class _Base(BaseHTTPRequestHandler):
    """Shared plumbing: JSON or text replies, quiet logs."""

    def _reply(self, body: str, content_type: str) -> None:
        payload = body.encode()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _json(self, document: object) -> None:
        self._reply(json.dumps(document), "application/json")

    def _not_found(self) -> None:
        self.send_response(404)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _drain_body(self) -> None:
        length = int(self.headers.get("Content-Length", 0))
        self.rfile.read(length)

    def log_message(self, *_args) -> None:  # keep the console quiet
        return


class WorkerHandler(_Base):
    """The normal worker: scans only."""

    def do_POST(self) -> None:  # noqa: N802 — http.server naming
        if self.path != "/checkv2":
            self._drain_body()
            self._not_found()
            return
        self._drain_body()
        self._json(
            {
                "action": "no action",
                "score": 1.2,
                "required_score": 15.0,
                "symbols": {"FAKE_SIGNAL": {"name": "fake", "score": 1.2}},
            }
        )


class ControllerHandler(_Base):
    """The controller worker: everything but scanning."""

    def do_GET(self) -> None:  # noqa: N802 — http.server naming
        if self.path == "/ping":
            self._reply("pong", "text/plain")
        elif self.path == "/stat":
            self._json(STAT)
        elif self.path == "/actions":
            self._json(ACTIONS)
        elif self.path == "/symbols":
            self._json(SYMBOLS)
        else:
            self._not_found()

    def do_POST(self) -> None:  # noqa: N802 — http.server naming
        if self.path not in ("/learnspam", "/learnham"):
            self._drain_body()
            self._not_found()
            return
        self._drain_body()
        # A real controller answers 200 once the classifier learned.
        self._reply("learned", "text/plain")


if __name__ == "__main__":
    # The controller runs beside the worker, as on a real host; both on
    # loopback, where the backend's defaults expect them.
    controller = HTTPServer(("127.0.0.1", 11334), ControllerHandler)
    threading.Thread(target=controller.serve_forever, daemon=True).start()
    HTTPServer(("127.0.0.1", 11333), WorkerHandler).serve_forever()
