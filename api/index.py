"""GET / - the dashboard page."""

from http.server import BaseHTTPRequestHandler

from leadflow import web

from _common import send


class handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        send(self, 200, "text/html; charset=utf-8", web.dashboard_html().encode())
