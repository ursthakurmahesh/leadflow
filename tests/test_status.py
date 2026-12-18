"""The status machine is the only thing allowed to move a lead."""

from __future__ import annotations

import pytest

from leadflow.status import STATUSES, IllegalTransition, assert_transition, can_transition


def test_the_happy_path_is_allowed():
    for current, target in [
        ("New", "Qualifying"),
        ("Qualifying", "Scored"),
        ("Scored", "Follow-up Sent"),
        ("Follow-up Sent", "Closed"),
    ]:
        assert can_transition(current, target)
        assert_transition(current, target)


def test_skipping_a_stage_is_refused():
    assert not can_transition("New", "Scored")
    with pytest.raises(IllegalTransition):
        assert_transition("New", "Scored")


def test_an_opted_out_lead_cannot_be_moved_again():
    assert can_transition("Scored", "Opted-out")
    for target in STATUSES:
        if target == "Opted-out":
            continue
        assert not can_transition("Opted-out", target)


def test_an_unknown_status_is_refused():
    with pytest.raises(IllegalTransition):
        assert_transition("Scored", "Archived")
