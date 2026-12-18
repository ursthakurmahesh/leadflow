"""Webhook simulator and dashboard, standard library only.

    python3 -m leadflow.server          # http://127.0.0.1:8000

POST /webhook/instagram and /webhook/website accept the payload shapes the
adapters expect. GET / serves a read-only dashboard of what the workflow has
done, which is what the demo video walks through.
"""

from __future__ import annotations

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from leadflow.llm import make_backend
from leadflow.pipeline import Pipeline
from leadflow.store import Store

DB_PATH = os.environ.get("LEADFLOW_DB", "leadflow.db")
BACKEND = make_backend()


def open_store() -> Store:
    """One connection per request: sqlite3 connections are thread-bound and this
    server is threaded, so a shared connection would raise on the first request."""
    return Store(DB_PATH)


class Handler(BaseHTTPRequestHandler):
    server_version = "leadflow/0.3"

    def log_message(self, fmt: str, *args: Any) -> None:  # quieter console
        print(f"{self.address_string()} {fmt % args}")

    # ------------------------------------------------------------------ GET
    def do_GET(self) -> None:
        path = self.path.split("?")[0]
        if path == "/":
            self._send(200, "text/html; charset=utf-8", DASHBOARD.encode())
        elif path == "/api/leads":
            store = open_store()
            try:
                self._send(200, "application/json", json.dumps({"leads": store.list_leads(50)}).encode())
            finally:
                store.close()
        elif path.startswith("/api/leads/"):
            store = open_store()
            lead = store.get_lead(path.rsplit("/", 1)[-1])
            if not lead:
                self._send(404, "application/json", b'{"error":"not found"}')
                return
            body = {"lead": lead, "activity": store.activities(lead["id"]), "audit": store.audits(lead["id"]),
                    "messages": store.messages(lead["id"])}
            store.close()
            self._send(200, "application/json", json.dumps(body).encode())
        elif path == "/api/health":
            store = open_store()
            try:
                self._send(200, "application/json", json.dumps({"status": "ok", "store": store.stats()}).encode())
            finally:
                store.close()
        else:
            self._send(404, "text/plain", b"not found")

    # ----------------------------------------------------------------- POST
    def do_POST(self) -> None:
        path = self.path.split("?")[0]
        if path not in ("/webhook/instagram", "/webhook/website"):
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
        store = open_store()
        try:
            result = Pipeline(store, BACKEND).process(payload, source)
        except Exception as exc:  # a bad payload must not take the server down
            self._send(422, "application/json", json.dumps({"error": str(exc)}).encode())
            return
        finally:
            store.close()
        self._send(200, "application/json", json.dumps(result, default=str).encode())

    def _send(self, status: int, content_type: str, body: bytes) -> None:
        self.send_response(status)
        self.send_header("content-type", content_type)
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


DASHBOARD = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<title>Leadflow dashboard</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
  :root { color-scheme: light; }
  body { margin: 0; font: 15px/1.5 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
         background: #fbf7f3; color: #17120f; }
  header { padding: 28px 32px 12px; }
  h1 { margin: 0 0 4px; font-size: 22px; letter-spacing: -0.01em; }
  .sub { color: #63534a; font-size: 13px; }
  .wrap { padding: 12px 32px 40px; display: grid; gap: 12px; }
  .row { background: #fff; border: 1px solid #ebe0d6; border-radius: 14px; padding: 14px 16px; }
  .top { display: flex; align-items: baseline; gap: 10px; flex-wrap: wrap; }
  .id { font: 12px ui-monospace, SFMono-Regular, Menlo, monospace; color: #7a695d; }
  .band { font-weight: 700; font-size: 12px; padding: 3px 9px; border-radius: 999px; }
  .Hot { background: #e9f7f0; color: #0c6b49; }
  .Warm { background: #eef4fe; color: #1d4ed8; }
  .Cold { background: #f4f4f5; color: #52525b; }
  .status { font-size: 12px; color: #63534a; }
  .need { margin: 6px 0 0; font-weight: 600; }
  .msg { margin: 8px 0 0; padding: 10px 12px; background: #fbf7f3; border-radius: 14px; font-size: 13px; }
  .meta { margin-top: 8px; font-size: 12px; color: #63534a; }
  .empty { color: #63534a; }
</style></head>
<body>
<header>
  <h1>Leadflow</h1>
  <div class="sub">Capture &rarr; qualify &rarr; store &rarr; score &rarr; act. Refreshing this page re-reads the store.</div>
</header>
<div class="wrap" id="leads"><p class="empty">loading…</p></div>
<script>
async function load() {
  const res = await fetch('/api/leads');
  const { leads } = await res.json();
  const wrap = document.getElementById('leads');
  if (!leads.length) {
    wrap.innerHTML = '<p class="empty">No leads yet. POST a payload to /webhook/instagram or /webhook/website.</p>';
    return;
  }
  wrap.innerHTML = leads.map(l => `
    <div class="row">
      <div class="top">
        <span class="id">${l.id}</span>
        <span class="band ${l.score || ''}">${l.score || 'unscored'}</span>
        <span class="status">${l.status} &middot; ${l.route || ''} &middot; ${l.source} &middot; confidence ${l.confidence ?? '-'}</span>
      </div>
      <p class="need">${escapeHtml(l.need || l.message || '')}</p>
      <div class="meta">${l.budget_amount ? 'budget ' + l.budget_amount + ' ' + (l.budget_currency || '') + ' &middot; ' : ''}
        ${l.timeline_days != null ? 'timeline ' + l.timeline_days + 'd &middot; ' : ''}
        ${l.service_interest || ''}</div>
      <div class="meta">${escapeHtml(l.score_reason || '')}</div>
    </div>`).join('');
}
function escapeHtml(s) { return String(s).replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c])); }
load();
</script>
</body></html>
"""


def seed_demo(pipeline: Pipeline) -> None:
    """Put the four demo leads through the workflow on a fresh store.

    A hosted demo opens on an empty page otherwise, which shows a reviewer the
    furniture and none of the behaviour. Only runs when the store has no leads,
    so a redeploy does not duplicate them.
    """
    from leadflow.cli import SAMPLES

    for name in ("hot", "warm", "cold", "adversarial"):
        sample = SAMPLES[name]
        pipeline.process(sample["payload"], sample["source"])
        print(f"seeded {name}")


def main() -> None:
    port = int(os.environ.get("PORT", "8000"))
    host = os.environ.get("HOST", "127.0.0.1")
    if os.environ.get("LEADFLOW_SEED_DEMO", "0") == "1":
        store = open_store()
        try:
            if store.stats().get("leads", 0) == 0:
                seed_demo(Pipeline(store, BACKEND))
        finally:
            store.close()
    server = ThreadingHTTPServer((host, port), Handler)
    print(f"leadflow dashboard on http://{host}:{port}  (store: {DB_PATH})")
    server.serve_forever()


if __name__ == "__main__":
    main()
