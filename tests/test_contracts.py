"""The extraction contract and the loop around the model call.

Part one is the schema itself: strict, with the cheap repairs that save a retry.
Part two is `call_json`, which owns accept, repair, give up and cost.
"""

from __future__ import annotations

import json

import pytest

from conftest import StubBackend, UnavailableBackend, extraction
from leadflow import prompts
from leadflow.llm import LLMUnavailable, PRICES, call_json
from leadflow.schema import SchemaError, coerce_scalars, validate_extraction


def test_a_complete_extraction_passes():
    assert validate_extraction(extraction())["service_interest"] == "software_development"


def test_a_missing_field_is_refused_and_named():
    payload = extraction()
    payload.pop("budget")

    with pytest.raises(SchemaError) as caught:
        validate_extraction(payload)

    assert any("budget" in error for error in caught.value.errors)


def test_a_value_outside_the_enum_is_refused():
    with pytest.raises(SchemaError):
        validate_extraction(extraction(service_interest="consulting"))


def test_an_extra_field_is_refused():
    with pytest.raises(SchemaError):
        validate_extraction(extraction(score="Hot"))


def test_a_budget_above_the_ceiling_is_refused():
    with pytest.raises(SchemaError):
        validate_extraction(extraction(budget={"amount": 999_000_000, "currency": "USD", "stated": True}))


def test_a_malformed_email_is_refused():
    payload = extraction()
    payload["contact"]["email"] = "riya at northwind"

    with pytest.raises(SchemaError):
        validate_extraction(payload)


def test_prose_instead_of_json_is_refused_with_a_reason():
    prose = "Sure, here is the JSON you asked for"
    with pytest.raises(SchemaError) as caught:
        validate_extraction(prose, prose)

    assert "not JSON" in str(caught.value)
    assert caught.value.raw == prose


def test_a_json_string_is_accepted():
    assert validate_extraction(json.dumps(extraction()))["language"] == "en"


def test_a_list_is_refused():
    with pytest.raises(SchemaError):
        validate_extraction([extraction()])


def test_scalars_the_model_sent_as_strings_are_retyped():
    payload = extraction()
    payload["budget"]["amount"] = "8000"
    payload["timeline"]["days"] = "21"
    payload["decision_maker"] = "yes"

    repaired = coerce_scalars(payload)

    assert repaired["budget"]["amount"] == 8000.0
    assert repaired["timeline"]["days"] == 21
    assert repaired["decision_maker"] is True
    # The original is untouched: the repair works on a copy.
    assert payload["budget"]["amount"] == "8000"


def test_an_unparseable_amount_becomes_null_rather_than_a_guess():
    payload = extraction()
    payload["budget"]["amount"] = "about eight thousand"

    assert coerce_scalars(payload)["budget"]["amount"] is None


# ---------------------------------------------------------------------------
# The loop around the model call
# ---------------------------------------------------------------------------


LEAD = "We need a CRM integration for our sales team."


def run(backend, prompt=f"LEAD MESSAGE:\n{LEAD}", validator=validate_extraction):
    return call_json(
        backend,
        prompt,
        system=None,
        prompt_version="extract.v2",
        schema_validator=validator,
        repair_prompt=lambda raw, errors: prompts.repair_prompt_for(raw, errors, LEAD),
    )


def test_a_valid_reply_is_accepted_on_the_first_attempt():
    call = run(StubBackend())

    assert call.attempts == 1
    assert call.repairs == []
    assert call.repaired is False
    assert call.data["service_interest"] == "software_development"


def test_an_invalid_reply_gets_one_repair_turn_and_is_then_accepted():
    broken = extraction()
    broken.pop("flags")
    backend = StubBackend(extraction_reply=[broken, extraction()])

    call = run(backend)

    assert call.attempts == 2
    assert call.repaired is True
    assert "flags" in " ".join(call.repairs)
    # The second prompt is a repair turn: it carries the errors and the lead again.
    assert "flags" in backend.prompts[-1]
    assert LEAD in backend.prompts[-1]


def test_two_bad_replies_give_up_with_an_error_rather_than_a_guess():
    broken = extraction()
    broken["service_interest"] = "consulting"
    backend = StubBackend(extraction_reply=[broken, broken])

    with pytest.raises(LLMUnavailable) as caught:
        run(backend)

    assert "service_interest" in str(caught.value)


def test_an_unreachable_model_raises_immediately():
    backend = UnavailableBackend()

    with pytest.raises(LLMUnavailable):
        run(backend)

    assert backend.calls == 1


def test_prose_is_treated_as_an_invalid_reply():
    backend = StubBackend(extraction_reply=["Sure! The lead looks hot.", extraction()])

    call = run(backend)

    assert call.repaired is True
    assert "Expecting value" in " ".join(call.repairs)


def test_string_scalars_are_repaired_before_validation():
    payload = extraction()
    payload["budget"]["amount"] = "8000"
    payload["decision_maker"] = "yes"
    backend = StubBackend(extraction_reply=json.dumps(payload))

    call = run(backend)

    assert call.attempts == 1
    assert call.data["budget"]["amount"] == 8000.0
    assert call.data["decision_maker"] is True


def test_the_cost_is_computed_from_the_tokens_and_the_price_list():
    model = "gemini-3.1-flash-lite-preview"
    backend = StubBackend(usage={"prompt_tokens": 1000, "output_tokens": 1000})
    backend.model = model

    call = run(backend)

    expected = (1000 / 1_000_000) * PRICES[model]["input"] + (1000 / 1_000_000) * PRICES[model]["output"]
    assert call.cost_usd == pytest.approx(expected, rel=1e-6)


def test_an_offline_run_costs_nothing():
    backend = StubBackend()
    backend.model = "offline"

    assert run(backend).cost_usd == 0.0


def test_the_prompt_and_the_model_are_recorded():
    backend = StubBackend()

    call = run(backend)

    assert call.prompt_version == "extract.v2"
    assert call.model == "stub"
    assert call.raw
