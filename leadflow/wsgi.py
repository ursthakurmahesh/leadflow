"""A WSGI view of the same routes, for hosts that speak WSGI rather than sockets.

The local server is a `BaseHTTPRequestHandler`; a serverless platform wants a
callable. Both end up in `leadflow.web`, so the routing table exists once.
"""

from __future__ import annotations

import json
from typing import Any, Callable, Iterable
from urllib.parse import parse_qs

from leadflow import web


def _respond(start_response: Callable, status: int, content_type: str, body: bytes) -> Iterable[bytes]:
    start_response(f"{status} {_REASONS.get(status, 'OK')}", [
        ("content-type", content_type),
        ("content-length", str(len(body))),
    ])
    return [body]


_REASONS = {200: "OK", 400: "Bad Request", 404: "Not Found", 422: "Unprocessable Entity"}


def _json(start_response: Callable, payload: Any, status: int = 200) -> Iterable[bytes]:
    return _respond(start_response, status, "application/json", json.dumps(payload, default=str).encode())


def app(environ: dict[str, Any], start_response: Callable) -> Iterable[bytes]:
    path = environ.get("PATH_INFO", "/") or "/"
    method = environ.get("REQUEST_METHOD", "GET").upper()

    if method == "GET":
        if path in ("/", "/index.html"):
            return _respond(start_response, 200, "text/html; charset=utf-8", web.dashboard_html().encode())
        if path == "/api/leads":
            return _json(start_response, web.list_leads())
        if path == "/api/lead":
            lead_id = (parse_qs(environ.get("QUERY_STRING", "")).get("id") or [""])[0]
            detail = web.lead_detail(lead_id) if lead_id else None
            return _json(start_response, detail) if detail else _json(start_response, {"error": "not found"}, 404)
        if path == "/api/health":
            return _json(start_response, web.health())

    if method == "POST" and path in ("/api/instagram", "/api/website", "/webhook/instagram", "/webhook/website"):
        length = int(environ.get("CONTENT_LENGTH") or 0)
        raw = environ["wsgi.input"].read(length) if length else b"{}"
        source = "instagram" if path.endswith("instagram") else "website"
        try:
            payload = json.loads(raw or b"{}")
            return _json(start_response, web.ingest(payload, source))
        except Exception as exc:  # a bad payload must not take the function down
            return _json(start_response, {"error": str(exc)}, 422)

    return _respond(start_response, 404, "text/plain", b"not found")
