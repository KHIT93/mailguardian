"""A minimal fake Rspamd worker for local end-to-end runs.

Answers the re-scan call (``POST /checkv2``) with a clean scan so the
release flow can run where no real Rspamd exists — the e2e browser test
and smoke runs on dev machines. Development tooling only; the test
suite fakes the client at the service layer instead.
"""

import json
from http.server import BaseHTTPRequestHandler, HTTPServer


class Handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:  # noqa: N802 — http.server naming
        length = int(self.headers.get("Content-Length", 0))
        self.rfile.read(length)
        body = json.dumps(
            {
                "action": "no action",
                "score": 1.2,
                "required_score": 15.0,
                "symbols": {"FAKE_SIGNAL": {"name": "fake", "score": 1.2}},
            }
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args) -> None:  # keep the console quiet
        return


if __name__ == "__main__":
    HTTPServer(("127.0.0.1", 11333), Handler).serve_forever()
