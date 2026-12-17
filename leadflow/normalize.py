"""Source adapters.

Instagram and the website speak different dialects; everything downstream speaks
`NormalizedLead`. Each adapter also produces a stable `source_event_id`, which is
what makes a repeated webhook harmless.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


@dataclass
class NormalizedLead:
    source: str
    source_event_id: str
    message: str
    name: str | None = None
    email: str | None = None
    phone: str | None = None
    handle: str | None = None
    company: str | None = None
    location: str | None = None
    received_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    meta: dict[str, Any] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def idempotency_key(self) -> str:
        """Same source event twice -> same key. Different payload -> different key."""
        return f"{self.source}:{self.source_event_id}"


class NormalizationError(ValueError):
    pass


def _payload_hash(payload: dict[str, Any]) -> str:
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(blob).hexdigest()[:24]


def normalize_instagram(payload: dict[str, Any]) -> NormalizedLead:
    """Accepts the three Instagram entry points: DM, comment and lead form."""
    if payload.get("object") not in (None, "instagram"):
        raise NormalizationError("payload is not an Instagram webhook")

    entry = (payload.get("entry") or [{}])[0]

    messaging = entry.get("messaging") or []
    if messaging:
        item = messaging[0]
        sender = item.get("sender") or {}
        message = item.get("message") or {}
        text = message.get("text") or ""
        if not text:
            raise NormalizationError("Instagram DM carried no text")
        return NormalizedLead(
            source="instagram",
            source_event_id=f"dm:{message.get('mid') or _payload_hash(payload)}",
            message=text,
            handle=sender.get("username") or sender.get("id"),
            meta={"kind": "dm", "sender_id": sender.get("id")},
            raw=payload,
        )

    for change in entry.get("changes") or []:
        if change.get("field") == "comments":
            value = change.get("value") or {}
            text = value.get("text") or ""
            if not text:
                raise NormalizationError("Instagram comment carried no text")
            author = value.get("from") or {}
            return NormalizedLead(
                source="instagram",
                source_event_id=f"comment:{value.get('id') or _payload_hash(payload)}",
                message=text,
                handle=author.get("username") or author.get("id"),
                meta={"kind": "comment", "post_id": (value.get("media") or {}).get("id")},
                raw=payload,
            )

        if change.get("field") == "leadgen":
            value = change.get("value") or {}
            fields = {row.get("name"): (row.get("values") or [None])[0] for row in value.get("field_data") or []}
            message = fields.get("message") or fields.get("custom_question") or ""
            if not message:
                raise NormalizationError("Instagram lead form carried no message field")
            return NormalizedLead(
                source="instagram",
                source_event_id=f"leadgen:{value.get('leadgen_id') or _payload_hash(payload)}",
                message=message,
                name=fields.get("full_name"),
                email=fields.get("email"),
                phone=fields.get("phone_number"),
                handle=fields.get("instagram_username"),
                company=fields.get("company_name"),
                meta={"kind": "lead_form", "form_id": value.get("form_id")},
                raw=payload,
            )

    raise NormalizationError("unrecognised Instagram payload shape")


WEBSITE_FIELD_ALIASES = {
    "name": ["name", "full_name", "fullname", "your_name"],
    "email": ["email", "email_address", "work_email"],
    "phone": ["phone", "phone_number", "mobile", "whatsapp"],
    "company": ["company", "company_name", "organisation", "organization"],
    "location": ["location", "city", "country", "region"],
    "message": ["message", "project", "details", "enquiry", "enquiry_details", "comments"],
    "budget": ["budget", "budget_range", "estimated_budget"],
    "timeline": ["timeline", "deadline", "start_date", "when"],
}


def normalize_website(payload: dict[str, Any]) -> NormalizedLead:
    """Accepts a website contact form post, flat or nested under `fields`."""
    fields: dict[str, Any] = dict(payload.get("fields") or {})
    for key, value in payload.items():
        if key not in ("fields", "meta") and not isinstance(value, dict):
            fields.setdefault(key, value)

    lowered = {str(k).strip().lower(): v for k, v in fields.items()}
    picked: dict[str, Any] = {}
    for canonical, aliases in WEBSITE_FIELD_ALIASES.items():
        for alias in aliases:
            if alias in lowered and lowered[alias] not in (None, ""):
                picked[canonical] = lowered[alias]
                break

    # Budget and timeline hints belong in the message so the extractor reads them
    # in the same place as everything else.
    message = str(picked.get("message") or "").strip()
    extras = []
    if picked.get("budget"):
        extras.append(f"Budget: {picked['budget']}")
    if picked.get("timeline"):
        extras.append(f"Timeline: {picked['timeline']}")
    if extras:
        message = f"{message}\n({'; '.join(extras)})"

    if not message:
        raise NormalizationError("website form carried no message")

    event_id = payload.get("submission_id") or payload.get("id") or _payload_hash(payload)
    return NormalizedLead(
        source="website",
        source_event_id=f"form:{event_id}",
        message=message,
        name=picked.get("name"),
        email=picked.get("email"),
        phone=picked.get("phone"),
        company=picked.get("company"),
        location=picked.get("location"),
        received_at=payload.get("submitted_at") or datetime.now(timezone.utc).isoformat(),
        meta={"kind": "website_form", "page": payload.get("page") or (payload.get("meta") or {}).get("page")},
        raw=payload,
    )


ADAPTERS = {"instagram": normalize_instagram, "website": normalize_website}


def normalize(source: str, payload: dict[str, Any]) -> NormalizedLead:
    try:
        adapter = ADAPTERS[source]
    except KeyError as exc:
        raise NormalizationError(f"no adapter for source {source!r}") from exc
    return adapter(payload)


def normalize_auto(payload: dict[str, Any]) -> NormalizedLead:
    """Pick the adapter from the payload itself, as a webhook router would."""
    if payload.get("object") == "instagram" or "entry" in payload:
        return normalize_instagram(payload)
    return normalize_website(payload)
