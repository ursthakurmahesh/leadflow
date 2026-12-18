"""GET /api/leads - the queue."""

from http.server import BaseHTTPRequestHandler

from leadflow import web

from _common import send_json


class handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        send_json(self, web.list_leads())
