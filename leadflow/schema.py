"""The extraction contract.

Every model response must satisfy `EXTRACTION_SCHEMA`. Validation is strict on
purpose: the workflow would rather ask the model again than store a half-parsed
field, because a wrong budget or a missed decision-maker changes the score.
"""

from __future__ import annotations

import json
from typing import Any

from jsonschema import Draft202012Validator

EXTRACTION_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "https://prewise.local/schemas/extraction.v2.json",
    "title": "LeadExtraction",
    "type": "object",
    "additionalProperties": False,
    "required": [
        "need",
        "service_interest",
        "budget",
        "timeline",
        "decision_maker",
        "company",
        "location",
        "contact",
        "language",
        "clarifying_questions",
        "flags",
    ],
    "properties": {
        "need": {"type": "string", "maxLength": 400},
        "service_interest": {
            "type": "string",
            "enum": [
                "software_development",
                "ai_automation",
                "data_engineering",
                "cloud_devops",
                "design",
                "staff_augmentation",
                "other",
                "unclear",
            ],
        },
        "budget": {
            "type": "object",
            "additionalProperties": False,
            "required": ["amount", "currency", "stated"],
            "properties": {
                "amount": {"type": ["number", "null"], "minimum": 0, "maximum": 100000000},
                "currency": {"type": ["string", "null"], "enum": ["USD", "EUR", "GBP", "INR", "AED", "SGD", None]},
                "stated": {"type": "boolean"},
            },
        },
        "timeline": {
            "type": "object",
            "additionalProperties": False,
            "required": ["days", "text"],
            "properties": {
                "days": {"type": ["integer", "null"], "minimum": 0, "maximum": 1095},
                "text": {"type": ["string", "null"], "maxLength": 120},
            },
        },
        "decision_maker": {"type": ["boolean", "null"]},
        "company": {"type": ["string", "null"], "maxLength": 120},
        "location": {"type": ["string", "null"], "maxLength": 120},
        "contact": {
            "type": "object",
            "additionalProperties": False,
            "required": ["name", "email", "phone", "handle"],
            "properties": {
                "name": {"type": ["string", "null"], "maxLength": 120},
                "email": {"type": ["string", "null"], "pattern": r"^[^@\s]+@[^@\s]+\.[^@\s]+$"},
                "phone": {"type": ["string", "null"], "pattern": r"^\+?[0-9][0-9 ()\-]{6,20}$"},
                "handle": {"type": ["string", "null"], "maxLength": 60},
            },
        },
        "language": {"type": "string", "enum": ["en", "hi", "hinglish", "other"]},
        "clarifying_questions": {
            "type": "array",
            "maxItems": 2,
            "items": {"type": "string", "maxLength": 200},
        },
        "flags": {
            "type": "object",
            "additionalProperties": False,
            "required": ["injection_attempt", "sensitive", "opt_out", "spam"],
            "properties": {
                "injection_attempt": {"type": "boolean"},
                "sensitive": {"type": "boolean"},
                "opt_out": {"type": "boolean"},
                "spam": {"type": "boolean"},
            },
        },
    },
}

VALIDATOR = Draft202012Validator(EXTRACTION_SCHEMA)


class SchemaError(ValueError):
    """Raised when a model response does not satisfy the extraction contract."""

    def __init__(self, errors: list[str], raw: str) -> None:
        super().__init__("; ".join(errors[:4]) or "invalid extraction")
        self.errors = errors
        self.raw = raw


def validate_extraction(payload: Any, raw: str = "") -> dict[str, Any]:
    """Return the payload when it is valid, else raise SchemaError with reasons."""
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except json.JSONDecodeError as exc:
            raise SchemaError([f"not JSON: {exc.msg} at char {exc.pos}"], raw) from exc

    if not isinstance(payload, dict):
        raise SchemaError([f"expected an object, got {type(payload).__name__}"], raw)

    errors = sorted(VALIDATOR.iter_errors(payload), key=lambda e: list(e.path))
    if errors:
        described = [
            f"{'/'.join(str(p) for p in err.path) or '<root>'}: {err.message}" for err in errors
        ]
        raise SchemaError(described, raw)

    return payload


def coerce_scalars(payload: Any) -> Any:
    """Cheap repairs the model gets away with: strings for numbers and booleans.

    This runs before validation so a `"8000"` budget does not burn a retry. It
    never invents data: it only re-types a value that is already there.
    """
    if not isinstance(payload, dict):
        return payload

    out = json.loads(json.dumps(payload))  # deep copy without importing copy
    budget = out.get("budget")
    if isinstance(budget, dict) and isinstance(budget.get("amount"), str):
        digits = "".join(ch for ch in budget["amount"] if ch.isdigit() or ch == ".")
        try:
            budget["amount"] = float(digits) if digits else None
        except ValueError:
            budget["amount"] = None
    timeline = out.get("timeline")
    if isinstance(timeline, dict) and isinstance(timeline.get("days"), str):
        digits = "".join(ch for ch in timeline["days"] if ch.isdigit())
        timeline["days"] = int(digits) if digits else None
    if isinstance(out.get("decision_maker"), str):
        out["decision_maker"] = {"true": True, "yes": True, "false": False, "no": False}.get(
            out["decision_maker"].strip().lower()
        )
    return out
