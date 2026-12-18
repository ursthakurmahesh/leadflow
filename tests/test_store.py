"""SQLite store: the round trip, the unique identity keys and idempotency."""

from __future__ import annotations

from leadflow.store import Store


def lead_row(**overrides):
    row = {
        "id": "lead_test_1",
        "source": "instagram",
        "source_event_id": "dm:mid_1",
        "idempotency_key": "instagram:dm:mid_1",
        "received_at": "2026-12-18T07:00:00+00:00",
        "name": "Riya Shah",
        "email": "riya@northwind.com",
        "phone": None,
        "handle": "northwind_riya",
        "company": "Northwind Logistics",
        "location": "Mumbai",
        "message": "We need a CRM integration.",
        "status": "New",
        "owner": "ai-agent",
    }
    row.update(overrides)
    return row


def test_a_lead_survives_the_round_trip_with_its_json_columns(store):
    store.insert_lead(lead_row(), [("email:riya@northwind.com", "email")])

    lead = store.get_lead("lead_test_1")

    assert lead is not None
    assert lead["name"] == "Riya Shah"
    assert lead["status"] == "New"
    assert lead["company"] == "Northwind Logistics"
    assert store.identities_for("lead_test_1") == ["email:riya@northwind.com"]


def test_an_update_writes_structured_fields_and_reads_them_back(store):
    store.insert_lead(lead_row(), [])

    store.update_lead(
        "lead_test_1",
        status="Scored",
        score="Hot",
        confidence=0.82,
        clarifying_questions=["What budget range have you set aside?"],
        flags={"injection_attempt": False, "sensitive": False, "opt_out": False, "spam": False},
        signals={"total": 15, "caps": []},
        budget_amount=8000.0,
        budget_currency="USD",
        timeline_days=21,
    )

    lead = store.get_lead("lead_test_1")

    assert lead["status"] == "Scored"
    assert lead["score"] == "Hot"
    assert lead["confidence"] == 0.82
    assert lead["clarifying_questions"] == ["What budget range have you set aside?"]
    assert lead["flags"]["opt_out"] is False
    assert lead["signals"]["total"] == 15
    assert lead["budget_amount"] == 8000.0
    assert lead["timeline_days"] == 21


def test_the_same_identity_key_cannot_point_at_two_leads(store):
    store.insert_lead(lead_row(), [("email:riya@northwind.com", "email")])
    store.insert_lead(lead_row(id="lead_test_2", idempotency_key="website:form:sub_1"), [
        ("email:riya@northwind.com", "email")
    ])

    # One row per key is what makes the merge reliable; without the unique index
    # a second lead silently claims the same person.
    rows = store.conn.execute(
        "SELECT COUNT(*) AS n FROM lead_identities WHERE key = ?", ("email:riya@northwind.com",)
    ).fetchone()
    assert rows["n"] == 1
    # The second insert is ignored rather than raising, so a duplicate webhook
    # cannot break the workflow.
    assert store.find_by_identities(["email:riya@northwind.com"]) == "lead_test_1"


def test_identity_lookup_finds_the_lead_from_any_key(store):
    store.insert_lead(lead_row(), [("email:riya@northwind.com", "email"), ("handle:northwind_riya", "handle")])

    assert store.find_by_identities(["handle:northwind_riya"]) == "lead_test_1"
    assert store.find_by_identities(["phone:9845040171"]) is None


def test_idempotency_returns_the_first_response(store):
    assert store.get_idempotent("instagram:dm:mid_1") is None

    store.put_idempotent("instagram:dm:mid_1", "lead_test_1", {"lead_id": "lead_test_1", "status": "Scored"})

    assert store.get_idempotent("instagram:dm:mid_1") == {"lead_id": "lead_test_1", "status": "Scored"}


def test_a_message_can_only_be_sent_once_per_key(store):
    store.insert_lead(lead_row(), [])

    first = store.add_message("lead_test_1", "email", "booking_offer.v1", "Hi Riya,", "sent", "lead_test_1:booking:1")
    second = store.add_message("lead_test_1", "email", "booking_offer.v1", "Hi Riya,", "sent", "lead_test_1:booking:1")

    assert first is True
    assert second is False
    assert store.message_count("lead_test_1") == 1


def test_audit_activity_handover_and_errors_are_recorded(store):
    store.insert_lead(lead_row(), [])

    store.add_activity("lead_test_1", "captured", {"source": "instagram"})
    store.add_audit("lead_test_1", "extract", input={"message": "hi"}, decision={"repaired": False}, attempts=1)
    store.add_handover("lead_test_1", "confidence below floor", "human_review")
    store.add_error("lead_test_1", "extract", "connection refused", attempts=2)

    assert [row["kind"] for row in store.activities("lead_test_1")] == ["captured"]
    audit = store.audits("lead_test_1")
    assert audit[0]["stage"] == "extract"
    assert audit[0]["attempts"] == 1
    assert store.handovers()[0]["queue"] == "human_review"
    assert store.errors()[0]["message"] == "connection refused"


def test_the_stats_add_up(store):
    store.insert_lead(lead_row(), [])
    store.add_message("lead_test_1", "email", "clarify.v1", "Hi,", "sent", "k1")

    stats = store.stats()

    assert stats["leads"] == 1
    assert stats["messages"] == 1
    assert stats["audit_rows"] == 0


def test_a_second_connection_sees_what_the_first_wrote(tmp_path):
    path = tmp_path / "shared.db"
    first = Store(path)
    first.insert_lead(lead_row(), [])
    first.close()

    second = Store(path)
    try:
        assert second.get_lead("lead_test_1")["email"] == "riya@northwind.com"
    finally:
        second.close()
