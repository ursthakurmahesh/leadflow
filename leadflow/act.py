"""Routing and actions.

Two rules shape this file. Messages are built from templates that only ever
insert facts already stored on the lead, so nothing is invented. And the routing
decision is made in code from the score, the confidence and the flags, so a
persuasive message cannot route itself.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

MAX_AUTOMATED_MESSAGES = 2  # per lead, across all channels
CONFIDENCE_FLOOR = 0.55     # below this a human decides
DEMO_MEETING_LINK = "https://meet.google.com/demo-leadflow-consult"
DEMO_SLOT = "tomorrow at 11:00 IST"  # from the calendar stub, never from the model


@dataclass
class Action:
    kind: str            # booking | clarify | follow_up | nurture | park | handover | none
    status: str          # the status the lead should move to
    template_id: str | None = None
    channel: str | None = None
    body: str | None = None
    queue: str | None = None
    reason: str = ""


def _first_name(lead: dict[str, Any]) -> str | None:
    name = (lead.get("name") or "").strip()
    return name.split()[0] if name else None


def _need_short(lead: dict[str, Any]) -> str:
    """A short, factual phrase for the message body.

    The extractor often returns the whole message as `need`, including the
    greeting and the budget sentence. Templates should read like a person wrote
    them, so the clause that names the need is picked out and the commercial
    detail is left to the fields that already hold it.
    """
    need = (lead.get("need") or lead.get("message") or "").strip().rstrip(".")
    low = need.lower()
    for marker in ("we need ", "i need ", "need ", "we want ", "looking for ", "we are looking for "):
        index = low.find(marker)
        if index > 0:
            need = need[index + len(marker):]
            break
    for stop in (", budget", ", and", ", our budget", ", timeline", ". "):
        cut = need.lower().find(stop)
        if cut > 12:
            need = need[:cut]
            break
    words = need.split()
    return " ".join(words[:14]) + ("…" if len(words) > 14 else "")


def _channel(lead: dict[str, Any]) -> str:
    if lead.get("email"):
        return "email"
    if lead.get("phone"):
        return "whatsapp"
    return "instagram_dm"


def build_message(template_id: str, lead: dict[str, Any], extraction: dict[str, Any]) -> str:
    """Templates insert only stored facts. Missing facts drop the sentence."""
    greeting = f"Hi {_first_name(lead)}," if _first_name(lead) else "Hi,"
    need = _need_short(lead)

    if template_id == "booking_offer.v1":
        return (
            f"{greeting} thanks for the detail on {need}. "
            f"I can hold a 30-minute consultation for {DEMO_SLOT}: {DEMO_MEETING_LINK} "
            "If that time does not suit, reply with two windows that do and I will move it. "
            "Nothing is booked until you confirm."
        )

    if template_id == "clarify.v1":
        questions = extraction.get("clarifying_questions") or []
        listed = " ".join(f"{i + 1}. {q}" for i, q in enumerate(questions[:2]))
        return (
            f"{greeting} thanks for getting in touch about {need}. "
            f"Two quick questions so I can point you at the right person: {listed} "
            "Reply here and I will pick it up."
        )

    if template_id == "follow_up.v1":
        return (
            f"{greeting} thanks for the note about {need}. "
            "I have logged it with the team and someone will come back with next steps. "
            "If anything changes on your side, reply to this message."
        )

    raise ValueError(f"unknown template {template_id!r}")


def decide(lead: dict[str, Any], extraction: dict[str, Any], band: str, confidence: float,
           message_count: int) -> Action:
    flags = extraction.get("flags") or {}
    contact = extraction.get("contact") or {}

    if flags.get("opt_out"):
        return Action("none", "Opted-out", reason="lead asked not to be contacted")

    if flags.get("sensitive"):
        return Action("handover", "Handed Over", queue="trust_safety",
                      reason="complaint, legal or abusive language")

    if flags.get("injection_attempt"):
        return Action("handover", "Handed Over", queue="human_review",
                      reason="message tried to steer the workflow")

    if confidence < CONFIDENCE_FLOOR:
        return Action("handover", "Handed Over", queue="human_review",
                      reason=f"confidence {confidence:.2f} below floor {CONFIDENCE_FLOOR}")

    if message_count >= MAX_AUTOMATED_MESSAGES:
        return Action("handover", "Handed Over", queue="human_review",
                      reason=f"already sent {message_count} automated messages")

    channel = _channel(lead)

    if band == "Hot":
        template = "booking_offer.v1"
        return Action("booking", "Follow-up Sent", template, channel,
                      build_message(template, lead, extraction), reason="hot lead, booking offered")

    if band == "Warm":
        template = "clarify.v1" if extraction.get("clarifying_questions") else "follow_up.v1"
        return Action("clarify" if template == "clarify.v1" else "follow_up", "Follow-up Sent", template,
                      channel, build_message(template, lead, extraction),
                      reason="warm lead, missing detail asked for" if template == "clarify.v1"
                      else "warm lead, personalised follow-up")

    if flags.get("spam"):
        return Action("park", "Closed", reason="spam, no contact made")

    if not (contact.get("email") or contact.get("phone") or contact.get("handle")):
        return Action("park", "Closed", reason="cold lead with no contactable channel")

    return Action("nurture", "Nurturing", reason="cold lead, 30-day nurture, no message sent")
