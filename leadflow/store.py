"""SQLite store: leads, identities, activity, audit, messages, handovers, errors.

Three ideas carry the data-quality requirements:

* `lead_identities` gives every lead a set of normalised identity keys (email,
  phone, handle, name+company) with a UNIQUE index, so the same person arriving
  from two channels resolves to one record.
* `idempotency` maps a webhook key to the response already produced for it, so a
  replayed webhook returns the first answer instead of acting twice.
* `audit` records the input, the model output, the decision, the action and the
  model and prompt versions for every lead, which is what makes the workflow
  explainable after the fact.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

SCHEMA = """
CREATE TABLE IF NOT EXISTS leads (
    id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    source_event_id TEXT NOT NULL,
    idempotency_key TEXT NOT NULL UNIQUE,
    received_at TEXT NOT NULL,
    name TEXT, email TEXT, phone TEXT, handle TEXT, company TEXT, location TEXT,
    message TEXT NOT NULL,
    need TEXT, service_interest TEXT,
    budget_amount REAL, budget_currency TEXT, budget_stated INTEGER,
    timeline_days INTEGER, timeline_text TEXT,
    decision_maker INTEGER, language TEXT,
    clarifying_questions TEXT,
    flags TEXT,
    score TEXT, score_reason TEXT, confidence REAL, signals TEXT,
    status TEXT NOT NULL,
    owner TEXT,
    route TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS lead_identities (
    key TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    lead_id TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS activities (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lead_id TEXT NOT NULL,
    ts TEXT NOT NULL,
    kind TEXT NOT NULL,
    detail TEXT
);

CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lead_id TEXT NOT NULL,
    ts TEXT NOT NULL,
    stage TEXT NOT NULL,
    input TEXT, model_output TEXT, decision TEXT, action TEXT,
    model TEXT, prompt_version TEXT,
    latency_ms INTEGER, prompt_tokens INTEGER, output_tokens INTEGER, cost_usd REAL,
    attempts INTEGER, error TEXT
);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lead_id TEXT NOT NULL,
    ts TEXT NOT NULL,
    channel TEXT NOT NULL,
    template_id TEXT NOT NULL,
    body TEXT NOT NULL,
    status TEXT NOT NULL,
    idempotency_key TEXT UNIQUE
);

CREATE TABLE IF NOT EXISTS handovers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lead_id TEXT NOT NULL,
    ts TEXT NOT NULL,
    reason TEXT NOT NULL,
    queue TEXT NOT NULL,
    status TEXT NOT NULL,
    note TEXT
);

CREATE TABLE IF NOT EXISTS errors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lead_id TEXT,
    ts TEXT NOT NULL,
    stage TEXT NOT NULL,
    message TEXT NOT NULL,
    attempts INTEGER NOT NULL,
    resolved INTEGER NOT NULL DEFAULT 0,
    payload TEXT
);

CREATE TABLE IF NOT EXISTS idempotency (
    key TEXT PRIMARY KEY,
    lead_id TEXT,
    response TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Store:
    def __init__(self, path: str | Path = "leadflow.db") -> None:
        self.path = str(path)
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    # ---------------------------------------------------------------- leads
    def insert_lead(self, lead: dict[str, Any], identities: Iterable[tuple[str, str]]) -> None:
        payload = dict(lead)
        for key in ("flags", "signals", "clarifying_questions"):
            if isinstance(payload.get(key), (dict, list)):
                payload[key] = json.dumps(payload[key])
        payload.setdefault("created_at", now())
        payload["updated_at"] = now()
        columns = ", ".join(payload)
        marks = ", ".join("?" for _ in payload)
        self.conn.execute(f"INSERT INTO leads ({columns}) VALUES ({marks})", tuple(payload.values()))
        for key, kind in identities:
            self.conn.execute(
                "INSERT OR IGNORE INTO lead_identities (key, kind, lead_id, created_at) VALUES (?, ?, ?, ?)",
                (key, kind, lead["id"], now()),
            )
        self.conn.commit()

    def update_lead(self, lead_id: str, **fields: Any) -> None:
        for key in ("flags", "signals", "clarifying_questions"):
            if key in fields and isinstance(fields[key], (dict, list)):
                fields[key] = json.dumps(fields[key])
        fields["updated_at"] = now()
        assignments = ", ".join(f"{k} = ?" for k in fields)
        self.conn.execute(f"UPDATE leads SET {assignments} WHERE id = ?", (*fields.values(), lead_id))
        self.conn.commit()

    def get_lead(self, lead_id: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM leads WHERE id = ?", (lead_id,)).fetchone()
        return self._row(row) if row else None

    def list_leads(self, limit: int = 100) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM leads ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        return [self._row(r) for r in rows]

    @staticmethod
    def _row(row: sqlite3.Row) -> dict[str, Any]:
        out = dict(row)
        for key in ("flags", "signals", "clarifying_questions"):
            if out.get(key):
                try:
                    out[key] = json.loads(out[key])
                except json.JSONDecodeError:
                    pass
        return out

    # ------------------------------------------------------------ identities
    def find_by_identities(self, keys: Iterable[str]) -> str | None:
        for key in keys:
            row = self.conn.execute("SELECT lead_id FROM lead_identities WHERE key = ?", (key,)).fetchone()
            if row:
                return row["lead_id"]
        return None

    def identities_for(self, lead_id: str) -> list[str]:
        rows = self.conn.execute("SELECT key FROM lead_identities WHERE lead_id = ?", (lead_id,)).fetchall()
        return [r["key"] for r in rows]

    def add_identities(self, lead_id: str, identities: Iterable[tuple[str, str]]) -> None:
        for key, kind in identities:
            self.conn.execute(
                "INSERT OR IGNORE INTO lead_identities (key, kind, lead_id, created_at) VALUES (?, ?, ?, ?)",
                (key, kind, lead_id, now()),
            )
        self.conn.commit()

    # ---------------------------------------------------------- idempotency
    def get_idempotent(self, key: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT response FROM idempotency WHERE key = ?", (key,)).fetchone()
        return json.loads(row["response"]) if row else None

    def put_idempotent(self, key: str, lead_id: str | None, response: dict[str, Any]) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO idempotency (key, lead_id, response, created_at) VALUES (?, ?, ?, ?)",
            (key, lead_id, json.dumps(response), now()),
        )
        self.conn.commit()

    # ------------------------------------------------------------- activity
    def add_activity(self, lead_id: str, kind: str, detail: dict[str, Any] | str) -> None:
        self.conn.execute(
            "INSERT INTO activities (lead_id, ts, kind, detail) VALUES (?, ?, ?, ?)",
            (lead_id, now(), kind, detail if isinstance(detail, str) else json.dumps(detail)),
        )
        self.conn.commit()

    def activities(self, lead_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM activities WHERE lead_id = ? ORDER BY id", (lead_id,)).fetchall()
        return [dict(r) for r in rows]

    # ---------------------------------------------------------------- audit
    def add_audit(self, lead_id: str, stage: str, **fields: Any) -> None:
        for key in ("input", "model_output", "decision", "action"):
            if key in fields and not isinstance(fields[key], str):
                fields[key] = json.dumps(fields[key])
        row = {
            "lead_id": lead_id,
            "ts": now(),
            "stage": stage,
            "input": None, "model_output": None, "decision": None, "action": None,
            "model": None, "prompt_version": None,
            "latency_ms": None, "prompt_tokens": None, "output_tokens": None, "cost_usd": None,
            "attempts": None, "error": None,
        }
        row.update(fields)
        columns = ", ".join(row)
        marks = ", ".join("?" for _ in row)
        self.conn.execute(f"INSERT INTO audit ({columns}) VALUES ({marks})", tuple(row.values()))
        self.conn.commit()

    def audits(self, lead_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM audit WHERE lead_id = ? ORDER BY id", (lead_id,)).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------- messages
    def add_message(
        self, lead_id: str, channel: str, template_id: str, body: str, status: str, idempotency_key: str
    ) -> bool:
        """Returns False when this message was already sent (same idempotency key)."""
        try:
            self.conn.execute(
                "INSERT INTO messages (lead_id, ts, channel, template_id, body, status, idempotency_key)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (lead_id, now(), channel, template_id, body, status, idempotency_key),
            )
            self.conn.commit()
            return True
        except sqlite3.IntegrityError:
            return False

    def messages(self, lead_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM messages WHERE lead_id = ? ORDER BY id", (lead_id,)).fetchall()
        return [dict(r) for r in rows]

    def message_count(self, lead_id: str) -> int:
        row = self.conn.execute("SELECT COUNT(*) AS n FROM messages WHERE lead_id = ?", (lead_id,)).fetchone()
        return int(row["n"])

    # ------------------------------------------------------------ handovers
    def add_handover(self, lead_id: str, reason: str, queue: str, note: str = "") -> None:
        self.conn.execute(
            "INSERT INTO handovers (lead_id, ts, reason, queue, status, note) VALUES (?, ?, ?, ?, ?, ?)",
            (lead_id, now(), reason, queue, "open", note),
        )
        self.conn.commit()

    def handovers(self) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM handovers ORDER BY id DESC").fetchall()
        return [dict(r) for r in rows]

    # --------------------------------------------------------------- errors
    def add_error(self, lead_id: str | None, stage: str, message: str, attempts: int, payload: Any = None) -> None:
        self.conn.execute(
            "INSERT INTO errors (lead_id, ts, stage, message, attempts, payload) VALUES (?, ?, ?, ?, ?, ?)",
            (lead_id, now(), stage, message, attempts, json.dumps(payload) if payload is not None else None),
        )
        self.conn.commit()

    def errors(self) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM errors ORDER BY id DESC").fetchall()
        return [dict(r) for r in rows]

    # ---------------------------------------------------------------- stats
    def stats(self) -> dict[str, int]:
        def count(table: str) -> int:
            return int(self.conn.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()["n"])

        return {
            "leads": count("leads"),
            "messages": count("messages"),
            "handovers": count("handovers"),
            "errors": count("errors"),
            "audit_rows": count("audit"),
        }
