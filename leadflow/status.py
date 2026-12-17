"""Lead status machine.

Transitions are enforced here, in code, not in a prompt. A model can propose a
status; only this table can make one happen.
"""

from __future__ import annotations

STATUSES = (
    "New",
    "Qualifying",
    "Scored",
    "Follow-up Sent",
    "Nurturing",
    "Handed Over",
    "Closed",
    "Opted-out",
)

TRANSITIONS: dict[str, set[str]] = {
    "New": {"Qualifying", "Opted-out"},
    "Qualifying": {"Scored", "Handed Over", "Opted-out"},
    "Scored": {"Follow-up Sent", "Nurturing", "Handed Over", "Closed", "Opted-out"},
    "Follow-up Sent": {"Handed Over", "Closed", "Opted-out"},
    "Nurturing": {"Handed Over", "Closed", "Opted-out"},
    "Handed Over": {"Closed", "Follow-up Sent", "Opted-out"},
    "Closed": {"Opted-out"},
    "Opted-out": set(),
}


class IllegalTransition(ValueError):
    pass


def can_transition(current: str, target: str) -> bool:
    return target in TRANSITIONS.get(current, set())


def assert_transition(current: str, target: str) -> None:
    if target not in STATUSES:
        raise IllegalTransition(f"unknown status {target!r}")
    if not can_transition(current, target):
        allowed = ", ".join(sorted(TRANSITIONS.get(current, set()))) or "nothing"
        raise IllegalTransition(f"{current} -> {target} is not allowed (allowed: {allowed})")
