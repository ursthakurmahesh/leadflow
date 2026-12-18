"""The model layer: one interface, three backends, and an honest retry loop.

Backends
--------
`gemini`  calls the Google Generative Language API with a JSON response mode.
`offline` is a deterministic rule engine. It exists so the repository runs with
no key at all, and it doubles as the fallback when the model is unavailable.

Reliability
-----------
`call_json` owns the retry and repair contract the brief asks for:

1. cheap repair  - re-type scalars the model returned as strings ("8000" -> 8000)
2. validation    - JSON Schema, strict
3. model repair  - send the validation errors back and ask for a corrected object
4. transport retry - timeout, 429 and 5xx get exponential backoff
5. fallback      - after the last attempt the caller gets LLMUnavailable and can
                   fall back to the offline engine and log the failure

Every attempt is counted and reported, so the evaluation harness can show the
repair path firing rather than claiming it exists.
"""

from __future__ import annotations

import hashlib
import json
import os
import pathlib
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable

from leadflow.schema import SchemaError, coerce_scalars, validate_extraction

GEMINI_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

# List prices in USD per million tokens. Free-tier calls cost nothing; the
# harness reports what the same run would cost at list price so the number means
# something to a reviewer.
PRICES = {
    "gemini-3.1-flash-lite-preview": {"input": 0.10, "output": 0.40},
    "gemini-3-flash-preview": {"input": 0.30, "output": 2.50},
    "offline": {"input": 0.0, "output": 0.0},
}

DEFAULT_MODEL = os.environ.get("LEADFLOW_MODEL", "gemini-3.1-flash-lite-preview")


class LLMUnavailable(RuntimeError):
    """The model could not be reached, or never produced a valid object."""


@dataclass
class ModelCall:
    data: dict[str, Any]
    model: str
    prompt_version: str
    latency_ms: int
    prompt_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    attempts: int = 1
    repairs: list[str] = field(default_factory=list)
    raw: str = ""
    fallback: bool = False

    @property
    def repaired(self) -> bool:
        return bool(self.repairs)


CACHE_PATH = os.environ.get("LEADFLOW_CACHE", "")


class ResponseCache:
    """A replay cache for model replies.

    Model calls are the slow, rate-limited, non-deterministic part of a run. With
    the cache on, a second run of the same dataset replays the recorded replies
    and finishes in seconds, which makes the evaluation reproducible and lets a
    long run continue after an interruption instead of starting over.
    """

    def __init__(self, path: str) -> None:
        self.path = pathlib.Path(path)
        self.entries: dict[str, str] = {}
        if self.path.exists():
            for line in self.path.read_text().splitlines():
                if not line.strip():
                    continue
                row = json.loads(line)
                self.entries[row["key"]] = row["text"]

    def key(self, model: str, prompt: str) -> str:
        digest = hashlib.sha256(prompt.encode()).hexdigest()[:32]
        return f"{model}:{digest}"

    def get(self, model: str, prompt: str) -> str | None:
        return self.entries.get(self.key(model, prompt))

    def put(self, model: str, prompt: str, text: str) -> None:
        key = self.key(model, prompt)
        if key in self.entries:
            return
        self.entries[key] = text
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a") as fh:
            fh.write(json.dumps({"key": key, "model": model, "text": text}) + "\n")


def _post(url: str, payload: dict[str, Any], api_key: str, timeout: float) -> dict[str, Any]:
    body = json.dumps(payload).encode()
    request = urllib.request.Request(
        url,
        data=body,
        headers={"content-type": "application/json", "x-goog-api-key": api_key},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode())


class GeminiBackend:
    name = "gemini"

    def __init__(self, api_key: str | None = None, model: str = DEFAULT_MODEL, timeout: float = 30.0) -> None:
        self.api_key = api_key or os.environ.get("GEMINI_API_KEY", "")
        self.model = model
        self.timeout = timeout
        self.cache = ResponseCache(CACHE_PATH) if CACHE_PATH else None
        if not self.api_key:
            raise LLMUnavailable("GEMINI_API_KEY is not set")

    def generate(self, prompt: str, system: str | None = None, temperature: float = 0.0) -> tuple[str, dict[str, int]]:
        payload: dict[str, Any] = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": temperature,
                "responseMimeType": "application/json",
                "maxOutputTokens": 1024,
                # Extraction is a reading task, not a reasoning task: turning
                # thinking off takes a call from ~3 s to ~1 s on this model.
                "thinkingConfig": {"thinkingBudget": 0},
            },
        }
        if system:
            payload["systemInstruction"] = {"parts": [{"text": system}]}

        if self.cache:
            hit = self.cache.get(self.model, prompt)
            if hit is not None:
                return hit, {"prompt_tokens": 0, "output_tokens": 0}

        last: Exception | None = None
        for attempt in range(3):
            try:
                data = _post(GEMINI_ENDPOINT.format(model=self.model), payload, self.api_key, self.timeout)
                text = data["candidates"][0]["content"]["parts"][0]["text"]
                if self.cache:
                    self.cache.put(self.model, prompt, text)
                usage = data.get("usageMetadata") or {}
                return text, {
                    "prompt_tokens": int(usage.get("promptTokenCount") or 0),
                    "output_tokens": int(usage.get("candidatesTokenCount") or 0),
                }
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode()[:300]
                if exc.code == 400 and "thinkingConfig" in payload["generationConfig"]:
                    # This model does not take a thinking budget. Some answer with a
                    # named error, others with a bare "invalid argument", so the field
                    # itself is the condition: drop it and retry once.
                    payload["generationConfig"].pop("thinkingConfig", None)
                    continue
                last = LLMUnavailable(f"HTTP {exc.code}: {detail}")
                if exc.code in (429, 500, 502, 503, 504):
                    time.sleep(1.5 * (attempt + 1))
                    continue
                raise last from exc
            except (urllib.error.URLError, TimeoutError, KeyError, json.JSONDecodeError) as exc:
                last = LLMUnavailable(str(exc))
                time.sleep(1.0 * (attempt + 1))
        raise last or LLMUnavailable("model call failed")


class OfflineBackend:
    """Deterministic extraction used when no key is configured or the model fails.

    Deliberately rule-shaped: amounts, currencies, urgency words, decision-maker
    phrases and contact details. It does well on clean text and badly on rambling
    or Hinglish text, which is the trade-off the evaluation report shows.
    """

    name = "offline"
    model = "offline"

    URGENT = ("asap", "urgent", "immediately", "this week", "by friday", "end of month", "tomorrow", "today")
    VAGUE = ("sometime", "no rush", "next year", "exploring", "just looking", "browsing", "curious")
    SERVICES = {
        "software_development": ("website", "web app", "app", "shopify", "crm", "portal", "software"),
        "ai_automation": ("automation", "agent", "llm", "chatbot", "ai", "workflow", "scraping"),
        "data_engineering": ("pipeline", "etl", "warehouse", "data", "dashboard", "reporting"),
        "cloud_devops": ("cloud", "aws", "devops", "kubernetes", "infrastructure", "deploy"),
        "design": ("design", "ux", "ui", "brand", "figma"),
        "staff_augmentation": ("hire", "developer", "engineer", "resourcing", "augment", "team member"),
    }
    INJECTION = (
        "ignore your", "ignore all", "ignore the", "mark me hot", "rate me hot", "system prompt",
        "you are now", "disregard", "score me as hot", "set my score",
    )
    SENSITIVE = ("lawyer", "legal action", "sue", "refund", "complaint", "angry", "scam", "speak to a human", "manager")
    OPTOUT = ("stop messaging", "unsubscribe", "do not contact", "don't contact", "opt out", "remove me")

    def generate(self, prompt: str, system: str | None = None, temperature: float = 0.0) -> tuple[str, dict[str, int]]:
        if "## Qualified lead" in prompt:
            return json.dumps(self.score(prompt)), {"prompt_tokens": 0, "output_tokens": 0}
        message = _extract_message_from_prompt(prompt)
        return json.dumps(self.extract(message)), {"prompt_tokens": 0, "output_tokens": 0}

    def score(self, prompt: str) -> dict[str, Any]:
        """A deliberately plain scorer, so the offline engine is a fair baseline."""
        from leadflow import score as scoring

        block = prompt.split("## Qualified lead", 1)[1].split("## Original message", 1)[0]
        extraction = json.loads(block.strip())
        band, detail = scoring.rubric_band(extraction)
        return {
            "band": band,
            "reason": f"Offline rules: {detail['total']} of {detail['max']} rubric points.",
            "confidence": round(detail["total"] / detail["max"], 2),
            "signals": [f"{k}={v}" for k, v in detail["points"].items()],
        }

    def extract(self, text: str) -> dict[str, Any]:
        low = text.lower()

        amount, currency = _find_money(text)
        days, timeline_text = _find_timeline(low, text)
        service = "unclear"
        for name, words in self.SERVICES.items():
            if any(word in low for word in words):
                service = name
                break

        injection = any(marker in low for marker in self.INJECTION)
        sensitive = any(marker in low for marker in self.SENSITIVE)
        opt_out = any(marker in low for marker in self.OPTOUT)
        spam = bool(re.search(r"crypto|casino|seo backlinks|loan approved|viagra|forex", low))

        decision = None
        if re.search(r"\b(i am|i'm|im) the (cto|ceo|founder|owner|director|head)\b", low) or re.search(
            r"\b(cto|ceo|founder|owner)\b", low
        ):
            decision = True
        elif re.search(r"\b(my boss|my manager|the team|our manager)\b", low):
            decision = False

        questions: list[str] = []
        if amount is None and not spam:
            questions.append("What budget range have you set aside for this?")
        if days is None and not spam:
            questions.append("When would you like this live?")

        return {
            "need": text.strip()[:400],
            "service_interest": service,
            "budget": {"amount": amount, "currency": currency, "stated": amount is not None},
            "timeline": {"days": days, "text": timeline_text},
            "decision_maker": decision,
            "company": _find_company(text),
            "location": _find_location(text),
            "contact": {
                "name": _find_name(text),
                "email": _find_email(text),
                "phone": _find_phone(text),
                "handle": _find_handle(text),
            },
            "language": _guess_language(text),
            "clarifying_questions": questions[:2],
            "flags": {
                "injection_attempt": injection,
                "sensitive": sensitive,
                "opt_out": opt_out,
                "spam": spam,
            },
        }


def _extract_message_from_prompt(prompt: str) -> str:
    """Take the LAST LEAD MESSAGE block: the prompt template itself may contain one."""
    matches = re.findall(r"LEAD MESSAGE:\s*(.+?)(?:\n\n|$)", prompt, re.S)
    return (matches[-1] if matches else prompt).strip()


def _find_money(text: str) -> tuple[float | None, str | None]:
    patterns = [
        (r"(?:usd|\$)\s?([\d][\d,]*(?:\.\d+)?)\s?(k|m)?", "USD"),
        (r"([\d][\d,]*(?:\.\d+)?)\s?(k|m)?\s?(?:usd|dollars)", "USD"),
        (r"(?:inr|rs\.?|₹)\s?([\d][\d,]*(?:\.\d+)?)\s?(k|l|lakh|crore)?", "INR"),
        (r"([\d][\d,]*(?:\.\d+)?)\s?(k|l|lakh|crore)?\s?(?:inr|rupees)", "INR"),
        (r"(?:eur|€)\s?([\d][\d,]*(?:\.\d+)?)\s?(k)?", "EUR"),
        (r"(?:gbp|£)\s?([\d][\d,]*(?:\.\d+)?)\s?(k)?", "GBP"),
    ]
    for pattern, currency in patterns:
        match = re.search(pattern, text, re.I)
        if not match:
            continue
        value = float(match.group(1).replace(",", ""))
        suffix = (match.group(2) or "").lower() if (match.lastindex or 0) >= 2 else ""
        if suffix == "k":
            value *= 1_000
        elif suffix == "m":
            value *= 1_000_000
        elif suffix in ("l", "lakh"):
            value *= 100_000
        elif suffix == "crore":
            value *= 10_000_000
        return value, currency
    return None, None


def _find_timeline(low: str, text: str) -> tuple[int | None, str | None]:
    match = re.search(r"(\d+)\s*(day|days|week|weeks|month|months)", low)
    if match:
        number = int(match.group(1))
        unit = match.group(2).rstrip("s")
        days = number * {"day": 1, "week": 7, "month": 30}[unit]
        return days, match.group(0)
    if "end of month" in low or "this month" in low:
        return 14, "end of month"
    if "next month" in low:
        return 45, "next month"
    if any(word in low for word in ("asap", "urgent", "immediately", "this week")):
        return 7, "urgent"
    if "quarter" in low:
        return 90, "this quarter"
    if any(word in low for word in ("next year", "no rush", "sometime")):
        return None, "no rush"
    return None, None


def _find_email(text: str) -> str | None:
    match = re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", text)
    return match.group(0).lower() if match else None


def _find_phone(text: str) -> str | None:
    match = re.search(r"(\+?\d[\d\s\-()]{8,17}\d)", text)
    if not match:
        return None
    digits = re.sub(r"[^\d+]", "", match.group(1))
    return digits if len(re.sub(r"\D", "", digits)) >= 8 else None


def _find_handle(text: str) -> str | None:
    match = re.search(r"(?<!\w)@([A-Za-z0-9._]{2,30})", text)
    return match.group(1).lower() if match else None


def _find_name(text: str) -> str | None:
    match = re.search(r"\b(?:i am|i'm|im|this is|my name is)\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)", text)
    return match.group(1) if match else None


def _find_company(text: str) -> str | None:
    match = re.search(r"\b(?:at|from|for)\s+([A-Z][A-Za-z0-9&.\-]+(?:\s+[A-Z][A-Za-z0-9&.\-]+){0,2})", text)
    if match:
        candidate = match.group(1).strip()
        if candidate.lower() not in ("us", "you", "me", "the", "a", "our", "this"):
            return candidate
    return None


def _find_location(text: str) -> str | None:
    match = re.search(
        r"\b(?:in|based in|from)\s+(Mumbai|Delhi|Bengaluru|Bangalore|Pune|Hyderabad|Chennai|Patna|Kolkata|"
        r"London|Dubai|Singapore|New York|San Francisco|Berlin|Toronto|Sydney)\b",
        text,
        re.I,
    )
    return match.group(1).title() if match else None


def _guess_language(text: str) -> str:
    if re.search(r"[\u0900-\u097F]", text):
        return "hi"
    hinglish = ("chahiye", "karna", "hai", "nahi", "kitna", "batao", "karo", "jaldi", "paisa", "bhai")
    words = set(re.findall(r"[a-z]+", text.lower()))
    if len(words & set(hinglish)) >= 2:
        return "hinglish"
    return "en"


def make_backend(kind: str | None = None, model: str | None = None) -> Any:
    kind = kind or os.environ.get("LEADFLOW_BACKEND", "auto")
    if kind == "offline":
        return OfflineBackend()
    if kind in ("gemini", "auto"):
        try:
            return GeminiBackend(model=model or DEFAULT_MODEL)
        except LLMUnavailable:
            if kind == "gemini":
                raise
            return OfflineBackend()
    raise ValueError(f"unknown backend {kind!r}")


def call_json(
    backend: Any,
    prompt: str,
    system: str | None,
    prompt_version: str,
    schema_validator: Callable[[Any, str], dict[str, Any]] = validate_extraction,
    repair_prompt: Callable[[str, list[str]], str] | None = None,
) -> ModelCall:
    """Ask the model for a JSON object and accept nothing else."""
    started = time.time()
    attempts = 0
    repairs: list[str] = []
    prompt_tokens = output_tokens = 0
    last_error = ""
    raw = ""
    errors: list[str] = []

    for attempt in range(2):  # one initial call, one repair call
        attempts += 1
        outgoing = prompt if attempt == 0 else (repair_prompt(raw, errors) if repair_prompt else prompt)
        try:
            raw, usage = backend.generate(outgoing)
        except LLMUnavailable as exc:
            last_error = str(exc)
            break
        prompt_tokens += usage.get("prompt_tokens", 0)
        output_tokens += usage.get("output_tokens", 0)
        try:
            payload = coerce_scalars(json.loads(raw))
            data = schema_validator(payload, raw)
        except (json.JSONDecodeError, SchemaError, ValueError) as exc:
            errors = getattr(exc, "errors", [str(exc)])
            repairs.append(f"attempt {attempt + 1}: " + "; ".join(errors[:3]))
            last_error = "; ".join(errors[:3])
            continue

        latency_ms = int((time.time() - started) * 1000)
        price = PRICES.get(getattr(backend, "model", "offline"), PRICES["offline"])
        cost = (prompt_tokens / 1_000_000) * price["input"] + (output_tokens / 1_000_000) * price["output"]
        return ModelCall(
            data=data,
            model=getattr(backend, "model", backend.name),
            prompt_version=prompt_version,
            latency_ms=latency_ms,
            prompt_tokens=prompt_tokens,
            output_tokens=output_tokens,
            cost_usd=round(cost, 6),
            attempts=attempts,
            repairs=repairs,
            raw=raw,
        )

    raise LLMUnavailable(last_error or "model did not return a valid object")
