"""Webhook simulator and dashboard, standard library only.

    python3 -m leadflow.server          # http://127.0.0.1:8000

POST /webhook/instagram and /webhook/website accept the payload shapes the
adapters expect. GET / serves a read-only dashboard of what the workflow has
done, which is what the demo video walks through.

The handlers here are thin: they turn a request into one call in `leadflow.web`
and serialise the answer. The same functions serve the hosted deployment, so
there is one implementation of the behaviour and two ways to reach it.
"""

from __future__ import annotations

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

from leadflow import web


class Handler(BaseHTTPRequestHandler):
    server_version = "leadflow/0.4"

    def log_message(self, fmt: str, *args: Any) -> None:  # quieter console
        print(f"{self.address_string()} {fmt % args}")

    # ------------------------------------------------------------------ GET
    def do_GET(self) -> None:
        url = urlparse(self.path)
        path = url.path
        if path == "/":
            self._send(200, "text/html; charset=utf-8", web.dashboard_html().encode())
        elif path == "/api/leads":
            self._json(web.list_leads())
        elif path == "/api/lead":
            lead_id = (parse_qs(url.query).get("id") or [""])[0]
            self._detail(lead_id)
        elif path.startswith("/api/leads/"):
            self._detail(path.rsplit("/", 1)[-1])
        elif path == "/api/health":
            self._json(web.health())
        else:
            self._send(404, "text/plain", b"not found")

    def _detail(self, lead_id: str) -> None:
        detail = web.lead_detail(lead_id) if lead_id else None
        if detail is None:
            self._send(404, "application/json", b'{"error":"not found"}')
        else:
            self._json(detail)

    # ----------------------------------------------------------------- POST
    def do_POST(self) -> None:
        path = urlparse(self.path).path
        if path not in ("/webhook/instagram", "/webhook/website", "/api/instagram", "/api/website"):
            self._send(404, "text/plain", b"not found")
            return
        length = int(self.headers.get("content-length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(raw or b"{}")
        except json.JSONDecodeError:
            self._send(400, "application/json", b'{"error":"body is not valid JSON"}')
            return
        source = "instagram" if path.endswith("instagram") else "website"
        try:
            result = web.ingest(payload, source)
        except Exception as exc:  # a bad payload must not take the server down
            self._send(422, "application/json", json.dumps({"error": str(exc)}).encode())
            return
        self._json(result)

    # ---------------------------------------------------------------- utils
    def _json(self, payload: Any) -> None:
        self._send(200, "application/json", json.dumps(payload, default=str).encode())

    def _send(self, status: int, content_type: str, body: bytes) -> None:
        self.send_response(status)
        self.send_header("content-type", content_type)
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def main() -> None:
    port = int(os.environ.get("PORT", "8000"))
    host = os.environ.get("HOST", "127.0.0.1")
    web.ensure_seed()
    server = ThreadingHTTPServer((host, port), Handler)
    print(f"leadflow dashboard on http://{host}:{port}  (store: {web.DB_PATH})")
    server.serve_forever()


if __name__ == "__main__":
    main()
