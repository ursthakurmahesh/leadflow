"""Adapters: three Instagram shapes and the website form become one lead."""

from __future__ import annotations

import pytest

from leadflow.normalize import (
    NormalizationError,
    normalize,
    normalize_auto,
    normalize_instagram,
    normalize_website,
)


def test_instagram_dm_keeps_the_sender_handle_and_message_id(instagram_dm):
    lead = normalize_instagram(instagram_dm)

    assert lead.source == "instagram"
    assert lead.handle == "northwind_riya"
    assert lead.source_event_id == "dm:mid_hot_1"
    assert lead.idempotency_key == "instagram:dm:mid_hot_1"
    assert "CRM integration" in lead.message
    assert lead.meta["kind"] == "dm"


def test_instagram_comment_uses_the_comment_id():
    payload = {
        "object": "instagram",
        "entry": [
            {
                "changes": [
                    {
                        "field": "comments",
                        "value": {
                            "id": "comment_991",
                            "text": "Do you build Shopify apps?",
                            "from": {"username": "shop_owner"},
                            "media": {"id": "media_1"},
                        },
                    }
                ]
            }
        ],
    }

    lead = normalize_instagram(payload)

    assert lead.source_event_id == "comment:comment_991"
    assert lead.handle == "shop_owner"
    assert lead.meta["post_id"] == "media_1"


def test_instagram_lead_form_maps_the_answered_fields():
    payload = {
        "object": "instagram",
        "entry": [
            {
                "changes": [
                    {
                        "field": "leadgen",
                        "value": {
                            "leadgen_id": "lg_42",
                            "form_id": "form_7",
                            "field_data": [
                                {"name": "full_name", "values": ["Riya Shah"]},
                                {"name": "email", "values": ["riya@northwind.com"]},
                                {"name": "phone_number", "values": ["+91 98450 40171"]},
                                {"name": "instagram_username", "values": ["northwind_riya"]},
                                {"name": "company_name", "values": ["Northwind Logistics"]},
                                {"name": "custom_question", "values": ["We need a CRM integration"]},
                            ],
                        },
                    }
                ]
            }
        ],
    }

    lead = normalize_instagram(payload)

    assert lead.source_event_id == "leadgen:lg_42"
    assert lead.name == "Riya Shah"
    assert lead.email == "riya@northwind.com"
    assert lead.company == "Northwind Logistics"
    assert lead.message == "We need a CRM integration"
    assert lead.meta["kind"] == "lead_form"


def test_website_form_reads_aliases_and_keeps_budget_in_the_message(website_form):
    lead = normalize_website(website_form)

    assert lead.source == "website"
    assert lead.source_event_id == "form:sub_warm_1"
    assert lead.name == "Meera Iyer"
    assert lead.email == "meera@stellarmed.in"
    assert lead.company == "Stellar Med"
    assert lead.meta["page"] == "/contact"


def test_website_form_appends_budget_and_timeline_hints():
    lead = normalize_website(
        {
            "submission_id": "sub_2",
            "fields": {
                "email": "cfo@example.com",
                "message": "We need a data warehouse.",
                "budget_range": "USD 20-30k",
                "timeline": "Q1",
            },
        }
    )

    assert "We need a data warehouse." in lead.message
    assert "Budget: USD 20-30k" in lead.message
    assert "Timeline: Q1" in lead.message


def test_a_payload_without_a_message_is_refused():
    with pytest.raises(NormalizationError):
        normalize_instagram({"object": "instagram", "entry": [{"messaging": [{"message": {"mid": "m1"}}]}]})

    with pytest.raises(NormalizationError):
        normalize_website({"fields": {"email": "nobody@example.com"}})


def test_an_unknown_source_is_refused():
    with pytest.raises(NormalizationError):
        normalize("telegram", {})


def test_the_same_payload_normalises_to_the_same_event_id():
    payload = {"fields": {"email": "a@b.com", "message": "We need an app."}}

    first = normalize_website(payload)
    second = normalize_website(payload)
    other = normalize_website({"fields": {"email": "a@b.com", "message": "We need a website."}})

    assert first.source_event_id == second.source_event_id
    assert first.source_event_id != other.source_event_id


def test_normalize_auto_picks_the_adapter_from_the_payload(instagram_dm, website_form):
    assert normalize_auto(instagram_dm).source == "instagram"
    assert normalize_auto(website_form).source == "website"
