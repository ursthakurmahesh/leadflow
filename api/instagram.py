"""POST /api/instagram - a instagram-shaped payload."""

from http.server import BaseHTTPRequestHandler

from leadflow import web

from _common import read_json, send_json


class handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        try:
            result = web.ingest(read_json(self), "instagram")
        except Exception as exc:
            send_json(self, {"error": str(exc)}, status=422)
            return
        send_json(self, result)
