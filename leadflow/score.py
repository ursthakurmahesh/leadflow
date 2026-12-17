"""Scoring: a rubric in code, a reason from the model, and guardrails between them.

The model proposes a band. The rubric computes one. When they disagree the rubric
wins and the disagreement is recorded, which is what stops a persuasive message
from talking its way into Hot.
"""

from __future__ import annotations

from typing import Any

WEIGHTS = {
    "intent": 3,        # how specific and deliverable the need is
    "budget": 3,        # a stated budget, sized for a services engagement
    "timeline": 3,      # urgency
    "authority": 2,     # decision-maker
    "fit": 3,           # service the company actually sells
    "contactability": 2,  # a way to reply that is not the same channel only
}

CORE_SERVICES = {
    "software_development",
    "ai_automation",
    "data_engineering",
    "cloud_devops",
    "design",
    "staff_augmentation",
}

BUDGET_FLOOR_USD = 3_000  # a small services engagement; below this, treat as unclear


def signals(extraction: dict[str, Any]) -> dict[str, int]:
    need = (extraction.get("need") or "").strip()
    service = extraction.get("service_interest")
    budget = extraction.get("budget") or {}
    timeline = extraction.get("timeline") or {}
    contact = extraction.get("contact") or {}

    intent = 3 if len(need) >= 40 and service not in (None, "unclear", "other") else (
        2 if len(need) >= 20 and service not in (None, "unclear") else (1 if need else 0)
    )

    amount = budget.get("amount")
    if budget.get("stated") and amount:
        budget_points = 3 if amount >= BUDGET_FLOOR_USD else 2
    elif budget.get("stated"):
        budget_points = 1
    else:
        budget_points = 0

    days = timeline.get("days")
    if days is None:
        timeline_points = 0
    elif days <= 14:
        timeline_points = 3
    elif days <= 30:
        timeline_points = 2
    elif days <= 90:
        timeline_points = 1
    else:
        timeline_points = 1

    authority = {True: 2, None: 1, False: 0}[extraction.get("decision_maker")]

    fit = 3 if service in CORE_SERVICES else 0

    has_email = bool(contact.get("email"))
    has_phone = bool(contact.get("phone"))
    contactability = 2 if (has_email or has_phone) else (1 if contact.get("handle") else 0)

    return {
        "intent": intent,
        "budget": budget_points,
        "timeline": timeline_points,
        "authority": authority,
        "fit": fit,
        "contactability": contactability,
    }


def rubric_band(extraction: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Return (band, detail). `detail` explains every cap that fired."""
    points = signals(extraction)
    total = sum(points.values())
    flags = extraction.get("flags") or {}
    contact = extraction.get("contact") or {}
    budget = extraction.get("budget") or {}
    timeline = extraction.get("timeline") or {}
    days = timeline.get("days")

    caps: list[str] = []

    if flags.get("spam") or flags.get("opt_out"):
        band = "Cold"
        caps.append("spam or opt-out")
    elif total >= 11 and budget.get("stated") and days is not None and days <= 30 and points["fit"] >= 3:
        band = "Hot"
    elif total >= 6:
        band = "Warm"
    else:
        band = "Cold"

    # Guardrail caps: each one can only move a lead down.
    if band == "Hot" and not (contact.get("email") or contact.get("phone")):
        band = "Warm"
        caps.append("no reply channel beyond the source app")
    if band == "Hot" and not budget.get("stated"):
        band = "Warm"
        caps.append("no stated budget")
    if band == "Hot" and days is None:
        band = "Warm"
        caps.append("no stated timeline")
    if flags.get("injection_attempt") and band == "Hot":
        band = "Warm"
        caps.append("message tried to steer the score")

    return band, {"points": points, "total": total, "max": sum(WEIGHTS.values()), "caps": caps}


def confidence(extraction: dict[str, Any], reliability: float, repairs: int,
               model_confidence: float | None = None) -> float:
    """How sure the workflow is of this lead's band.

    This measures evidence, not lead quality: a lead with no budget is not an
    uncertain read, it is a certain read of a lead with no budget. Evidence is how
    much of the picture the message actually gave us, damped by the model's own
    confidence, non-English text and any repair turn.
    """
    need = (extraction.get("need") or "").strip()
    contact = extraction.get("contact") or {}
    budget = extraction.get("budget") or {}
    timeline = extraction.get("timeline") or {}
    service = extraction.get("service_interest")

    evidence = 0.0
    evidence += 0.45 if len(need) >= 40 else (0.20 if len(need) >= 15 else 0.0)
    evidence += 0.15 if (contact.get("email") or contact.get("phone")) else 0.0
    evidence += 0.20 if (budget.get("stated") or timeline.get("days") is not None) else 0.0
    evidence += 0.20 if service not in (None, "unclear", "other") else 0.0

    value = reliability * (0.45 + 0.55 * evidence)
    if isinstance(model_confidence, (int, float)):
        value = 0.5 * value + 0.5 * float(model_confidence)
    if (extraction.get("language") or "en") != "en":
        value -= 0.08
    if repairs:
        value -= 0.10
    if (extraction.get("flags") or {}).get("injection_attempt"):
        value -= 0.10
    return round(max(0.05, min(0.97, value)), 2)


def reconcile(model_band: str | None, rubric: str) -> tuple[str, str | None]:
    """Keep the rubric's band; report an override when the model disagreed."""
    if not model_band:
        return rubric, None
    if model_band == rubric:
        return rubric, None
    return rubric, f"model said {model_band}, rubric said {rubric}"
