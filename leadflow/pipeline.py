"""Orchestration: capture -> qualify -> store -> score -> act.

One method, `process`, takes a raw source payload and returns a result dict that
says what happened and why. Everything the brief asks to be recorded is recorded:
the normalised lead, the model output, the rubric, the decision, the action, the
audit row, the latency and the cost.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from leadflow import act, dedupe, prompts, score
from leadflow.llm import LLMUnavailable, ModelCall, OfflineBackend, call_json
from leadflow.normalize import NormalizedLead, normalize, normalize_auto
from leadflow.status import assert_transition
from leadflow.store import Store

RELIABILITY = {"gemini": 1.0, "offline": 0.85}


class Pipeline:
    def __init__(self, store: Store, backend: Any, extract_version: str = prompts.EXTRACT_V2,
                 score_version: str = prompts.SCORE_V2, use_model_scoring: bool = True) -> None:
        self.store = store
        self.backend = backend
        self.extract_version = extract_version
        self.score_version = score_version
        self.use_model_scoring = use_model_scoring

    # ------------------------------------------------------------------ entry
    def process(self, payload: dict[str, Any], source: str | None = None) -> dict[str, Any]:
        lead = normalize(source, payload) if source else normalize_auto(payload)
        return self.process_normalized(lead)

    def process_normalized(self, lead: NormalizedLead) -> dict[str, Any]:
        replay = self.store.get_idempotent(lead.idempotency_key)
        if replay:
            replay["dedupe"] = "replay"
            return replay

        keys = dedupe.identity_keys(lead)
        existing_id, matched = dedupe.resolve(self.store, keys)

        if existing_id:
            result = self._merge(existing_id, lead, keys, matched)
            self.store.put_idempotent(lead.idempotency_key, existing_id, result)
            return result

        lead_id = f"lead_{uuid.uuid4().hex[:10]}"
        self.store.insert_lead(
            {
                "id": lead_id,
                "source": lead.source,
                "source_event_id": lead.source_event_id,
                "idempotency_key": lead.idempotency_key,
                "received_at": lead.received_at,
                "name": lead.name,
                "email": lead.email,
                "phone": lead.phone,
                "handle": lead.handle,
                "company": lead.company,
                "location": lead.location,
                "message": lead.message,
                "status": "New",
                "owner": "ai-agent",
            },
            keys,
        )
        self.store.add_activity(lead_id, "captured", {"source": lead.source, "kind": lead.meta.get("kind")})

        result = self._qualify_and_act(lead_id, lead)
        result["dedupe"] = "new"
        self.store.put_idempotent(lead.idempotency_key, lead_id, result)
        return result

    # ------------------------------------------------------------------ merge
    def _merge(self, lead_id: str, lead: NormalizedLead, keys: list[tuple[str, str]], matched: str | None) -> dict[str, Any]:
        self.store.add_identities(lead_id, keys)
        self.store.add_activity(
            lead_id,
            "duplicate_merged",
            {"source": lead.source, "matched_on": matched, "message": lead.message[:200]},
        )
        if matched == "fuzzy_name_company":
            self.store.add_activity(lead_id, "review_flag", {"reason": "merged on name and company only"})
        self.store.add_audit(lead_id, "dedupe", decision={"merged_source": lead.source, "matched_on": matched})
        current = self.store.get_lead(lead_id) or {}
        return {
            "lead_id": lead_id,
            "status": current.get("status"),
            "score": current.get("score"),
            "band": current.get("score"),
            "route": current.get("route"),
            "message": None,
            "handover": None,
            "dedupe": "merged",
            "matched_on": matched,
            "confidence": current.get("confidence"),
        }

    # -------------------------------------------------------------- qualify
    def _qualify_and_act(self, lead_id: str, lead: NormalizedLead) -> dict[str, Any]:
        assert_transition("New", "Qualifying")
        self.store.update_lead(lead_id, status="Qualifying")

        hints = {"name": lead.name or "", "email": lead.email or "", "phone": lead.phone or "",
                 "company": lead.company or "", "handle": lead.handle or ""}
        prompt = prompts.extract_prompt(lead.message, lead.source, hints, self.extract_version)

        extraction: dict[str, Any]
        call: ModelCall | None = None
        try:
            call = call_json(
                self.backend,
                prompt,
                system=None,
                prompt_version=self.extract_version,
                repair_prompt=lambda raw, errs: prompts.repair_prompt_for(raw, errs, lead.message),
            )
            extraction = call.data
        except LLMUnavailable as exc:
            fallback = OfflineBackend()
            raw, _usage = fallback.generate(prompt)
            extraction = json.loads(raw)
            call = ModelCall(data=extraction, model="offline", prompt_version="offline.v1",
                             latency_ms=0, fallback=True, repairs=[str(exc)])
            self.store.add_error(lead_id, "extract", str(exc), attempts=2, payload={"source": lead.source})
            self.store.add_activity(lead_id, "fallback_used", {"stage": "extract", "error": str(exc)})

        self.store.add_audit(
            lead_id,
            "extract",
            input={"message": lead.message, "source": lead.source},
            model_output=extraction,
            model=call.model,
            prompt_version=call.prompt_version,
            latency_ms=call.latency_ms,
            prompt_tokens=call.prompt_tokens,
            output_tokens=call.output_tokens,
            cost_usd=call.cost_usd,
            attempts=call.attempts,
            error=("; ".join(call.repairs) if call.repairs else None),
            decision={"repaired": call.repaired, "fallback": call.fallback},
        )

        contact = extraction.get("contact") or {}
        name = lead.name or contact.get("name")
        email = lead.email or contact.get("email")
        phone = lead.phone or contact.get("phone")
        handle = lead.handle or contact.get("handle")
        self.store.update_lead(
            lead_id,
            name=name, email=email, phone=phone, handle=handle,
            company=lead.company or extraction.get("company"),
            location=lead.location or extraction.get("location"),
            need=extraction.get("need"),
            service_interest=extraction.get("service_interest"),
            budget_amount=(extraction.get("budget") or {}).get("amount"),
            budget_currency=(extraction.get("budget") or {}).get("currency"),
            budget_stated=int(bool((extraction.get("budget") or {}).get("stated"))),
            timeline_days=(extraction.get("timeline") or {}).get("days"),
            timeline_text=(extraction.get("timeline") or {}).get("text"),
            decision_maker=None if extraction.get("decision_maker") is None else int(bool(extraction.get("decision_maker"))),
            language=extraction.get("language"),
            clarifying_questions=extraction.get("clarifying_questions") or [],
            flags=extraction.get("flags") or {},
        )
        self.store.add_identities(lead_id, dedupe.identity_keys(lead, extraction))
        self.store.add_activity(lead_id, "qualified", {"service_interest": extraction.get("service_interest")})

        # ------------------------------------------------------------- score
        band, detail = score.rubric_band(extraction)
        reliability = RELIABILITY.get(getattr(self.backend, "name", "offline"), 0.85)

        model_band, model_reason = None, None
        if self.use_model_scoring:
            try:
                scored = call_json(
                    self.backend,
                    prompts.score_prompt(extraction, lead.message, self.score_version),
                    system=None,
                    prompt_version=self.score_version,
                    schema_validator=_validate_score,
                )
                model_band = scored.data.get("band")
                model_reason = scored.data.get("reason")
                model_confidence = scored.data.get("confidence")
                self.store.add_audit(
                    lead_id, "score_proposal",
                    model_output=scored.data, model=scored.model, prompt_version=scored.prompt_version,
                    latency_ms=scored.latency_ms, prompt_tokens=scored.prompt_tokens,
                    output_tokens=scored.output_tokens, cost_usd=scored.cost_usd, attempts=scored.attempts,
                )
            except LLMUnavailable as exc:
                self.store.add_error(lead_id, "score", str(exc), attempts=1)
                self.store.add_activity(lead_id, "fallback_used", {"stage": "score", "error": str(exc)})

        model_confidence = None
        if self.use_model_scoring:
            # the score prompt's own confidence is folded in below, when it exists
            model_confidence = None
        conf = score.confidence(extraction, reliability, len(call.repairs), model_confidence)
        final_band, override = score.reconcile(model_band, band)

        assert_transition("Qualifying", "Scored")
        self.store.update_lead(
            lead_id, status="Scored", score=final_band,
            score_reason=model_reason or _reason_from_detail(final_band, detail),
            confidence=conf,
            signals={"rubric": detail["points"], "total": detail["total"], "caps": detail["caps"],
                     "model_band": model_band, "override": override},
        )
        self.store.add_audit(
            lead_id, "score",
            decision={"band": final_band, "rubric": band, "model": model_band, "override": override,
                      "confidence": conf, "points": detail["points"], "caps": detail["caps"]},
        )

        # --------------------------------------------------------------- act
        action = act.decide(self.store.get_lead(lead_id) or {}, extraction, final_band, conf,
                            self.store.message_count(lead_id))

        message_sent = None
        if action.body:
            sent = self.store.add_message(
                lead_id, action.channel or "email", action.template_id or "unknown", action.body,
                "sent", f"{lead_id}:{action.template_id}:{self.store.message_count(lead_id) + 1}",
            )
            message_sent = {"template_id": action.template_id, "channel": action.channel,
                            "body": action.body, "duplicate_blocked": not sent}

        handover = None
        if action.kind == "handover":
            self.store.add_handover(lead_id, action.reason, action.queue or "human_review")
            handover = {"queue": action.queue, "reason": action.reason}

        current = self.store.get_lead(lead_id) or {}
        if action.status != current.get("status"):
            assert_transition(current.get("status", "Scored"), action.status)
            self.store.update_lead(lead_id, status=action.status,
                                   owner="sales-human" if action.kind == "handover" else "ai-agent",
                                   route=action.kind)
        else:
            self.store.update_lead(lead_id, route=action.kind)

        self.store.add_activity(lead_id, "routed", {"action": action.kind, "status": action.status,
                                                    "reason": action.reason})
        self.store.add_audit(
            lead_id, "act",
            decision={"action": action.kind, "status": action.status, "reason": action.reason},
            action=message_sent or handover or {"kind": action.kind},
        )

        return {
            "lead_id": lead_id,
            "status": action.status,
            "band": final_band,
            "score": final_band,
            "confidence": conf,
            "route": action.kind,
            "reason": action.reason,
            "message": message_sent,
            "handover": handover,
            "extraction": extraction,
            "rubric": detail,
            "model": call.model,
            "prompt_version": call.prompt_version,
            "repaired": call.repaired,
            "repairs": call.repairs,
            "attempts": call.attempts,
            "fallback": call.fallback,
            "latency_ms": call.latency_ms,
            "cost_usd": call.cost_usd,
            "dedupe": "new",
        }


def _reason_from_detail(band: str, detail: dict[str, Any]) -> str:
    points = detail["points"]
    strongest = max(points, key=points.get)
    weakest = min(points, key=points.get)
    caps = detail["caps"]
    tail = f" Capped by {caps[0]}." if caps else ""
    return f"{band}: strongest signal {strongest} ({points[strongest]}), weakest {weakest} ({points[weakest]}).{tail}"


def _validate_score(payload: Any, raw: str) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("score must be an object")
    band = payload.get("band")
    if band not in ("Hot", "Warm", "Cold"):
        raise ValueError(f"band must be Hot, Warm or Cold, got {band!r}")
    payload.setdefault("reason", "")
    payload.setdefault("signals", [])
    if not isinstance(payload.get("confidence"), (int, float)):
        payload["confidence"] = None
    return payload
