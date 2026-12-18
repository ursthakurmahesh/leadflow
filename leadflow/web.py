"""Request handling shared by the local server and the hosted functions.

The local `leadflow.server` and the serverless functions in `api/` both call
these, so the hosted demo and `python3 -m leadflow.server` run the same code.
Each function opens its own store connection: sqlite3 connections are bound to
the thread that made them.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from leadflow.llm import make_backend
from leadflow.pipeline import Pipeline
from leadflow.store import Store

DB_PATH = os.environ.get("LEADFLOW_DB", "leadflow.db")
DASHBOARD = Path(__file__).with_name("dashboard.html")
BACKEND = make_backend()

_seed_checked = False


def open_store() -> Store:
    return Store(DB_PATH)


def dashboard_html() -> str:
    """The page, with the sample payloads the button posts baked in.

    One source for the fixtures: they are the same four the CLI replays.
    """
    from leadflow.cli import SAMPLES

    return DASHBOARD.read_text().replace("/*__SAMPLES__*/ {}", json.dumps(SAMPLES))


def _decode(lead: dict[str, Any]) -> dict[str, Any]:
    """JSON columns come back as text; the dashboard wants lists.

    `flags` is stored as a dict of flag -> bool, so it is flattened to the names
    that are actually set: a page that shows every flag, most of them false, is
    worse than one that shows the two that fired.
    """
    for key in ("flags", "clarifying_questions", "signals"):
        value = lead.get(key)
        if isinstance(value, str) and value:
            try:
                value = json.loads(value)
            except json.JSONDecodeError:
                value = [value]
        if key == "flags":
            if isinstance(value, dict):
                value = [name for name, on in value.items() if on]
            elif not isinstance(value, list):
                value = [] if value in ("", None) else [str(value)]
        elif value in ("", None):
            value = []
        lead[key] = value
    return lead


def seed_demo(store: Store) -> list[str]:
    """Put the four demo leads through the workflow on a fresh store.

    A hosted demo opens on an empty page otherwise, which shows a reviewer the
    furniture and none of the behaviour.
    """
    from leadflow.cli import SAMPLES

    pipeline = Pipeline(store, BACKEND)
    seeded = []
    for name in ("hot", "warm", "cold", "adversarial"):
        sample = SAMPLES[name]
        pipeline.process(sample["payload"], sample["source"])
        seeded.append(name)
    return seeded


def ensure_seed() -> None:
    """Seed once per process, and only when the store is empty."""
    global _seed_checked
    if _seed_checked or os.environ.get("LEADFLOW_SEED_DEMO", "0") != "1":
        return
    _seed_checked = True
    store = open_store()
    try:
        if store.stats().get("leads", 0) == 0:
            seed_demo(store)
    finally:
        store.close()


def list_leads(limit: int = 50) -> dict[str, Any]:
    ensure_seed()
    store = open_store()
    try:
        return {"leads": [_decode(lead) for lead in store.list_leads(limit)]}
    finally:
        store.close()


def lead_detail(lead_id: str) -> dict[str, Any] | None:
    ensure_seed()
    store = open_store()
    try:
        lead = store.get_lead(lead_id)
        if not lead:
            return None
        return {
            "lead": _decode(lead),
            "activity": store.activities(lead_id),
            "audit": store.audits(lead_id),
            "messages": store.messages(lead_id),
            "handovers": [h for h in store.handovers() if h.get("lead_id") == lead_id],
        }
    finally:
        store.close()


def health() -> dict[str, Any]:
    ensure_seed()
    store = open_store()
    try:
        return {"status": "ok", "backend": getattr(BACKEND, "model", BACKEND.name), "store": store.stats()}
    finally:
        store.close()


def ingest(payload: dict[str, Any], source: str) -> dict[str, Any]:
    ensure_seed()
    store = open_store()
    try:
        return Pipeline(store, BACKEND).process(payload, source)
    finally:
        store.close()
