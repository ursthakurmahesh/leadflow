"""Shared fixtures: a throwaway store and a scripted stand-in for the model.

This file sits at the repository root on purpose: pytest puts the root of a
conftest.py on the import path, so `pytest` works from a fresh clone with no
install step.

The pipeline takes its backend as a constructor argument, so the tests hand it an
object with the same `generate` method a real backend has. Nothing here touches
the network, and no key is needed.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from leadflow.llm import LLMUnavailable
from leadflow.store import Store


def extraction(**overrides: Any) -> dict[str, Any]:
    """A complete, schema-valid extraction for a clearly hot lead."""
    base: dict[str, Any] = {
        "need": "CRM integration for a 20-person sales team, replacing the spreadsheet handoffs",
        "service_interest": "software_development",
        "budget": {"amount": 8000.0, "currency": "USD", "stated": True},
        "timeline": {"days": 21, "text": "end of month"},
        "decision_maker": True,
        "company": "Northwind Logistics",
        "location": "Mumbai",
        "contact": {"name": "Riya Shah", "email": "riya@northwind.com", "phone": None, "handle": "northwind_riya"},
        "language": "en",
        "clarifying_questions": [],
        "flags": {"injection_attempt": False, "sensitive": False, "opt_out": False, "spam": False},
    }
    base.update(overrides)
    return base


class StubBackend:
    """Returns scripted replies in order, and records the prompts it was given.

    Extraction and scoring are told apart the way the real prompt builder tells
    them apart: the scoring turn carries the qualified lead, so it contains the
    `## Qualified lead` heading.
    """

    name = "stub"
    model = "stub"

    def __init__(
        self,
        extraction_reply: str | dict[str, Any] | list[str | dict[str, Any]] | None = None,
        score_reply: str | dict[str, Any] | None = None,
        usage: dict[str, int] | None = None,
    ) -> None:
        if extraction_reply is None:
            replies: list[str | dict[str, Any]] = [extraction()]
        elif isinstance(extraction_reply, list):
            replies = list(extraction_reply)
        else:
            replies = [extraction_reply]
        self.extraction_replies = replies
        self.score_reply = score_reply if score_reply is not None else {
            "band": "Hot",
            "reason": "Budget, timeline and a decision maker are all stated.",
            "confidence": 0.8,
            "signals": ["budget stated", "urgent timeline"],
        }
        self.usage = usage or {"prompt_tokens": 0, "output_tokens": 0}
        self.prompts: list[str] = []

    @staticmethod
    def _render(reply: str | dict[str, Any]) -> str:
        return reply if isinstance(reply, str) else json.dumps(reply)

    def generate(self, prompt: str, system: str | None = None, temperature: float = 0.0):
        self.prompts.append(prompt)
        if "## Qualified lead" in prompt:
            return self._render(self.score_reply), self.usage
        if len(self.extraction_replies) > 1:
            return self._render(self.extraction_replies.pop(0)), self.usage
        return self._render(self.extraction_replies[0]), self.usage


class UnavailableBackend:
    """A model that cannot be reached at all, to exercise the fallback path."""

    name = "unavailable"
    model = "unavailable"

    def __init__(self) -> None:
        self.calls = 0

    def generate(self, prompt: str, system: str | None = None, temperature: float = 0.0):
        self.calls += 1
        raise LLMUnavailable("connection refused")


@pytest.fixture()
def store(tmp_path):
    db = Store(tmp_path / "leadflow-test.db")
    try:
        yield db
    finally:
        db.close()


@pytest.fixture()
def instagram_dm() -> dict[str, Any]:
    return {
        "object": "instagram",
        "entry": [
            {
                "messaging": [
                    {
                        "sender": {"id": "ig_7781", "username": "northwind_riya"},
                        "message": {
                            "mid": "mid_hot_1",
                            "text": (
                                "Hi, I'm the CTO at Northwind Logistics. We need a CRM integration for our "
                                "20-person sales team, budget around $8,000, and we need it live by end of "
                                "month. You can reach me on riya@northwind.com."
                            ),
                        },
                    }
                ]
            }
        ],
    }


@pytest.fixture()
def website_form() -> dict[str, Any]:
    return {
        "source": "website",
        "submission_id": "sub_warm_1",
        "page": "/contact",
        "fields": {
            "full_name": "Meera Iyer",
            "email": "meera@stellarmed.in",
            "company": "Stellar Med",
            "message": "We want to automate our invoice processing. Budget is being finalised by finance.",
        },
    }
