"""GET /api/lead?id=<lead_id> - one lead with its activity, audit and messages."""

from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlparse

from leadflow import web

from _common import send_json


class handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        url = urlparse(self.path)
        lead_id = (parse_qs(url.query).get("id") or [""])[0] or url.path.rstrip("/").rsplit("/", 1)[-1]
        detail = web.lead_detail(lead_id) if lead_id else None
        if detail is None:
            send_json(self, {"error": "not found"}, status=404)
        else:
            send_json(self, detail)
