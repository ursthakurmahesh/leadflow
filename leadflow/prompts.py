"""Prompt loading. Prompts live in files so a version is a thing you can diff."""

from __future__ import annotations

from pathlib import Path

PROMPT_DIR = Path(__file__).parent / "prompts"

EXTRACT_V1 = "extract.v1"
EXTRACT_V2 = "extract.v2"
SCORE_V1 = "score.v1"
SCORE_V2 = "score.v2"
REPAIR = "repair"


def load(name: str) -> str:
    return (PROMPT_DIR / f"{name}.md").read_text().strip()


def extract_prompt(lead_message: str, source: str, hints: dict[str, str], version: str = EXTRACT_V2) -> str:
    """Build the user turn: the message plus any structured fields the channel gave us."""
    body = load(version)
    hint_lines = "\n".join(f"- {k}: {v}" for k, v in hints.items() if v)
    return (
        f"{body}\n\n## This lead\nSource: {source}\n"
        f"{('Fields supplied by the channel:' + chr(10) + hint_lines) if hint_lines else 'No extra fields supplied.'}\n\n"
        f"LEAD MESSAGE:\n{lead_message}\n"
    )


def repair_prompt(raw: str, errors: list[str]) -> str:
    template = load(REPAIR)
    listed = "\n".join(f"- {e}" for e in errors)
    return f"{template.format(errors=listed)}\n\nYour previous reply:\n{raw}\n\nLEAD MESSAGE:\n{_message_of(raw)}"


def _message_of(raw: str) -> str:
    """The repair turn carries no lead, so the caller swaps this out.

    Kept as a seam: `pipeline` builds the repair turn with the real message via
    `repair_prompt_for`.
    """
    return ""


def repair_prompt_for(raw: str, errors: list[str], lead_message: str) -> str:
    template = load(REPAIR)
    listed = "\n".join(f"- {e}" for e in errors)
    return f"{template.format(errors=listed)}\n\nYour previous reply:\n{raw}\n\nLEAD MESSAGE:\n{lead_message}\n"


def score_prompt(extraction: dict, lead_message: str, version: str = SCORE_V2) -> str:
    import json

    body = load(version)
    return (
        f"{body}\n\n## Qualified lead\n{json.dumps(extraction, indent=2)}\n\n"
        f"## Original message\n{lead_message}\n"
    )
