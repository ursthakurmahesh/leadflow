"""Identity resolution.

A person who messages on Instagram and later fills the website form is one lead,
not two. Strong keys (email, phone, Instagram handle) merge silently. The weaker
name+company key merges too, but records that it merged on a fuzzy match so a
human can review it.
"""

from __future__ import annotations

import re
from typing import Any

from leadflow.normalize import NormalizedLead

STRONG_KINDS = ("email", "phone", "handle")


def _slug(value: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (value or "").lower()).strip("-")


def identity_keys(lead: NormalizedLead, extraction: dict[str, Any] | None = None) -> list[tuple[str, str]]:
    """Return [(key, kind)] for every identity this lead provides."""
    keys: list[tuple[str, str]] = []

    email = (lead.email or (extraction or {}).get("contact", {}).get("email") or "").strip().lower()
    if email:
        keys.append((f"email:{email}", "email"))

    phone_raw = lead.phone or (extraction or {}).get("contact", {}).get("phone") or ""
    digits = re.sub(r"\D", "", phone_raw)
    if len(digits) >= 8:
        keys.append((f"phone:{digits[-10:]}", "phone"))

    handle = (lead.handle or (extraction or {}).get("contact", {}).get("handle") or "").strip().lower()
    if handle:
        keys.append((f"handle:{handle}", "handle"))

    name = (lead.name or (extraction or {}).get("contact", {}).get("name") or "").strip()
    company = (lead.company or (extraction or {}).get("company") or "").strip()
    if name and company:
        keys.append((f"nc:{_slug(name)}|{_slug(company)}", "name_company"))

    return keys


def resolve(store, keys: list[tuple[str, str]]) -> tuple[str | None, str | None]:
    """Return (lead_id, matched_key_kind) for an existing lead, if any."""
    strong = [key for key, kind in keys if kind in STRONG_KINDS]
    weak = [key for key, kind in keys if kind not in STRONG_KINDS]

    existing = store.find_by_identities(strong)
    if existing:
        matched = next((k for k in strong if k in store.identities_for(existing)), None)
        kind = "strong" if matched else "strong"
        return existing, kind

    existing = store.find_by_identities(weak)
    if existing:
        return existing, "fuzzy_name_company"

    return None, None
