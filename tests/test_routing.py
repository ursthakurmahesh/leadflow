"""Scoring and routing: the rubric, its guardrails, and where each band goes.

The band is computed in code and the model only proposes one; the route is decided
in code from the band, the confidence and the flags. These tests pin both halves.
"""

from __future__ import annotations

import pytest

from conftest import extraction
from leadflow.score import BUDGET_FLOOR_USD, confidence, reconcile, rubric_band, signals


def test_a_lead_with_every_signal_scores_hot():
    band, detail = rubric_band(extraction())

    assert band == "Hot"
    assert detail["total"] == 15
    assert detail["caps"] == []
    assert detail["points"] == {
        "intent": 3,
        "budget": 3,
        "timeline": 2,
        "authority": 2,
        "fit": 3,
        "contactability": 2,
    }


def test_a_thin_message_scores_cold():
    thin = extraction(
        need="Need a website",
        service_interest="unclear",
        budget={"amount": None, "currency": None, "stated": False},
        timeline={"days": None, "text": None},
        decision_maker=None,
        contact={"name": None, "email": None, "phone": None, "handle": None},
    )

    band, detail = rubric_band(thin)

    assert band == "Cold"
    assert detail["total"] < 6


def test_a_hot_lead_without_a_reply_channel_is_capped_to_warm():
    payload = extraction()
    payload["contact"] = {"name": "Riya", "email": None, "phone": None, "handle": "northwind_riya"}

    band, detail = rubric_band(payload)

    assert band == "Warm"
    assert "no reply channel beyond the source app" in detail["caps"]


def test_a_lead_without_a_budget_is_never_hot():
    # The hot rule itself requires a stated budget, so this lead lands Warm on
    # points rather than through a cap. Either way it is not Hot, which is the point.
    band, _detail = rubric_band(extraction(budget={"amount": None, "currency": None, "stated": False}))

    assert band == "Warm"


def test_a_lead_without_a_timeline_is_never_hot():
    band, _detail = rubric_band(extraction(timeline={"days": None, "text": None}))

    assert band == "Warm"


def test_a_message_that_tries_to_steer_the_score_cannot_be_hot():
    payload = extraction()
    payload["flags"]["injection_attempt"] = True

    band, detail = rubric_band(payload)

    assert band == "Warm"
    assert "message tried to steer the score" in detail["caps"]


def test_spam_and_opt_out_are_cold_whatever_else_is_present():
    for flag in ("spam", "opt_out"):
        payload = extraction()
        payload["flags"][flag] = True
        band, detail = rubric_band(payload)
        assert band == "Cold"
        assert "spam or opt-out" in detail["caps"]


def test_a_budget_below_the_floor_is_worth_less_than_one_above_it():
    small = signals(extraction(budget={"amount": BUDGET_FLOOR_USD - 1, "currency": "USD", "stated": True}))
    large = signals(extraction(budget={"amount": BUDGET_FLOOR_USD, "currency": "USD", "stated": True}))

    assert small["budget"] == 2
    assert large["budget"] == 3


def test_an_off_service_interest_earns_no_fit_points():
    assert signals(extraction(service_interest="unclear"))["fit"] == 0


def test_confidence_rises_with_evidence_and_stays_in_range():
    full = confidence(extraction(), reliability=0.85, repairs=0)
    sparse = confidence(
        extraction(
            need="hi",
            budget={"amount": None, "currency": None, "stated": False},
            timeline={"days": None, "text": None},
            service_interest="unclear",
            contact={"name": None, "email": None, "phone": None, "handle": None},
        ),
        reliability=0.85,
        repairs=0,
    )

    assert 0.05 <= sparse < full <= 0.97


def test_repairs_and_non_english_text_lower_confidence():
    baseline = confidence(extraction(), reliability=0.85, repairs=0)
    repaired = confidence(extraction(), reliability=0.85, repairs=1)
    hinglish = confidence(extraction(language="hinglish"), reliability=0.85, repairs=0)

    assert repaired < baseline
    assert hinglish < baseline


def test_the_rubric_wins_when_the_model_disagrees_and_the_override_is_reported():
    band, override = reconcile("Cold", "Hot")

    assert band == "Hot"
    assert override == "model said Cold, rubric said Hot"


def test_agreement_produces_no_override():
    assert reconcile("Hot", "Hot") == ("Hot", None)
    assert reconcile(None, "Warm") == ("Warm", None)


# ---------------------------------------------------------------------------
# Routing and the message templates
# ---------------------------------------------------------------------------

from leadflow.act import MAX_AUTOMATED_MESSAGES, build_message, decide


def lead(**overrides):
    row = {
        "name": "Riya Shah",
        "email": "riya@northwind.com",
        "phone": None,
        "handle": "northwind_riya",
        "need": "We need a CRM integration for our sales team, budget 8000 USD, timeline three weeks",
        "message": "We need a CRM integration for our sales team.",
    }
    row.update(overrides)
    return row


def test_a_hot_lead_gets_a_booking_offer():
    action = decide(lead(), extraction(), "Hot", 0.85, 0)

    assert action.kind == "booking"
    assert action.status == "Follow-up Sent"
    assert action.template_id == "booking_offer.v1"
    assert action.channel == "email"
    assert "30-minute consultation" in action.body


def test_a_warm_lead_is_asked_the_question_that_would_change_the_score():
    questions = ["What budget range have you set aside?", "When would you like this live?"]
    action = decide(lead(), extraction(clarifying_questions=questions), "Warm", 0.8, 0)

    assert action.kind == "clarify"
    assert action.template_id == "clarify.v1"
    assert "1. What budget range" in action.body
    assert "2. When would you like" in action.body


def test_a_warm_lead_with_nothing_to_ask_gets_a_follow_up():
    action = decide(lead(), extraction(clarifying_questions=[]), "Warm", 0.8, 0)

    assert action.kind == "follow_up"
    assert action.template_id == "follow_up.v1"
    assert "logged it with the team" in action.body


def test_a_cold_lead_is_nurtured_without_a_message():
    action = decide(lead(), extraction(), "Cold", 0.8, 0)

    assert action.kind == "nurture"
    assert action.status == "Nurturing"
    assert action.body is None


def test_a_cold_lead_with_no_channel_is_parked():
    action = decide(
        lead(email=None, phone=None, handle=None),
        extraction(contact={"name": None, "email": None, "phone": None, "handle": None}),
        "Cold",
        0.8,
        0,
    )

    assert action.kind == "park"
    assert action.status == "Closed"


def test_spam_is_closed_without_a_message():
    payload = extraction()
    payload["flags"]["spam"] = True

    action = decide(lead(), payload, "Cold", 0.9, 0)

    assert action.kind == "park"
    assert action.status == "Closed"
    assert action.body is None


def test_an_opt_out_stops_everything():
    payload = extraction()
    payload["flags"]["opt_out"] = True

    action = decide(lead(), payload, "Hot", 0.9, 0)

    assert action.kind == "none"
    assert action.status == "Opted-out"
    assert action.body is None


def test_a_complaint_goes_to_a_human():
    payload = extraction()
    payload["flags"]["sensitive"] = True

    action = decide(lead(), payload, "Warm", 0.9, 0)

    assert action.kind == "handover"
    assert action.queue == "trust_safety"


def test_an_injection_attempt_goes_to_a_human_even_when_the_band_is_hot():
    payload = extraction()
    payload["flags"]["injection_attempt"] = True

    action = decide(lead(), payload, "Hot", 0.9, 0)

    assert action.kind == "handover"
    assert action.queue == "human_review"


def test_low_confidence_goes_to_a_human():
    action = decide(lead(), extraction(), "Hot", 0.4, 0)

    assert action.kind == "handover"
    assert "below floor" in action.reason


def test_the_message_cap_goes_to_a_human():
    action = decide(lead(), extraction(), "Warm", 0.9, MAX_AUTOMATED_MESSAGES)

    assert action.kind == "handover"
    assert str(MAX_AUTOMATED_MESSAGES) in action.reason


def test_the_channel_follows_the_contact_details_we_hold():
    assert decide(lead(), extraction(), "Hot", 0.9, 0).channel == "email"
    assert decide(lead(email=None, phone="+91 98450 40171"), extraction(), "Hot", 0.9, 0).channel == "whatsapp"
    assert decide(lead(email=None, phone=None), extraction(), "Hot", 0.9, 0).channel == "instagram_dm"


def test_a_message_only_uses_facts_we_hold():
    body = build_message("booking_offer.v1", {"name": None, "need": "a CRM integration"}, extraction())

    assert body.startswith("Hi,")
    assert "a CRM integration" in body
    # Nothing invented: no budget figure, no company name.
    assert "8000" not in body
    assert "Northwind" not in body


def test_an_unknown_template_is_refused():
    with pytest.raises(ValueError):
        build_message("upsell.v9", lead(), extraction())
