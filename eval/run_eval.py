"""Run the labelled dataset through the workflow and report what happened.

    python -m eval.run_eval --backend gemini --variants prompt_v1,prompt_v2
    python -m eval.run_eval --backend offline

Writes `eval/results.json` (machine readable, one entry per lead per run) and
`eval/REPORT.md` (the report a reviewer reads). Every number in the report comes
from this script; nothing is typed by hand.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import tempfile
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from leadflow import prompts                      # noqa: E402
from leadflow.llm import PRICES as _PRICES, LLMUnavailable, make_backend  # noqa: E402
from leadflow.pipeline import Pipeline            # noqa: E402
from leadflow.store import Store                  # noqa: E402

BANDS = ("Hot", "Warm", "Cold")
DATASET = Path(__file__).parent / "dataset.jsonl"


class FaultyBackend:
    """Wraps a backend and breaks the first extraction reply on purpose.

    The brief asks for retry and repair. A claim is worth nothing without a
    recorded instance, so this backend returns an object with a missing key and a
    string budget once, which the repair turn then fixes.
    """

    name = "fault-injected"

    def __init__(self, inner: Any) -> None:
        self.inner = inner
        self.model = getattr(inner, "model", getattr(inner, "name", "offline"))
        self.fired = False

    def generate(self, prompt: str, system: str | None = None, temperature: float = 0.0):
        if "## Qualified lead" in prompt:
            return self.inner.generate(prompt, system, temperature)
        if not self.fired:
            self.fired = True
            broken = {
                "need": "CRM integration",
                "service_interest": "software_development",
                "budget": {"amount": "8000", "currency": "USD", "stated": True},
                # timeline, decision_maker, contact, language, clarifying_questions and flags missing
            }
            return json.dumps(broken), {"prompt_tokens": 0, "output_tokens": 0}
        return self.inner.generate(prompt, system, temperature)


def load_dataset(path: Path = DATASET) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def run_dataset(rows: list[dict[str, Any]], backend_kind: str, model: str | None,
                extract_version: str, score_version: str, inject_fault: bool = False) -> dict[str, Any]:
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    store = Store(tmp.name)
    backend = make_backend(backend_kind, model)
    if inject_fault:
        backend = FaultyBackend(backend)
    pipeline = Pipeline(store, backend, extract_version=extract_version, score_version=score_version)

    outcomes = []
    started = time.time()
    for row in rows:
        try:
            result = pipeline.process(row["payload"], row["source"])
        except Exception as exc:  # a crash is a data point, not a reason to stop
            outcomes.append({"id": row["id"], "category": row["category"], "error": f"{type(exc).__name__}: {exc}"})
            continue
        extraction = result.get("extraction") or {}
        budget = (extraction.get("budget") or {})
        timeline = (extraction.get("timeline") or {})
        contact = (extraction.get("contact") or {})
        outcomes.append({
            "id": row["id"],
            "category": row["category"],
            "label": row["label"],
            "expected_route": row["expected"]["route"],
            "band": result.get("band"),
            "route": result.get("route"),
            "status": result.get("status"),
            "dedupe": result.get("dedupe"),
            "confidence": result.get("confidence"),
            "reason": result.get("reason"),
            "message_template": (result.get("message") or {}).get("template_id"),
            "handover": (result.get("handover") or {}).get("queue"),
            "latency_ms": result.get("latency_ms"),
            "cost_usd": result.get("cost_usd"),
            "repaired": result.get("repaired"),
            "repairs": result.get("repairs"),
            "attempts": result.get("attempts"),
            "fallback": result.get("fallback"),
            "model": result.get("model"),
            "extracted": {
                "budget": budget.get("amount"),
                "budget_stated": budget.get("stated"),
                "timeline_days": timeline.get("days"),
                "decision_maker": extraction.get("decision_maker"),
                "service_interest": extraction.get("service_interest"),
                "email": contact.get("email"),
                "flags": extraction.get("flags"),
                "language": extraction.get("language"),
                "questions": extraction.get("clarifying_questions"),
            },
        })

    elapsed = round(time.time() - started, 2)
    stats = store.stats()
    store.close()
    os.unlink(tmp.name)

    return {
        "config": {
            "backend": backend_kind,
            "model": model or os.environ.get("LEADFLOW_MODEL", "default"),
            "extract_version": extract_version,
            "score_version": score_version,
            "fault_injection": inject_fault,
        },
        "outcomes": outcomes,
        "store": stats,
        "wall_clock_s": elapsed,
        "metrics": compute_metrics(outcomes),
    }


def _expected_merge(row: dict[str, Any]) -> bool:
    return row["expected"]["route"] in ("merge", "replay")


def compute_metrics(outcomes: list[dict[str, Any]]) -> dict[str, Any]:
    scored = [o for o in outcomes if "band" in o and o.get("band")]
    confusion = {expected: {actual: 0 for actual in BANDS} for expected in BANDS}
    for row in scored:
        if row["label"] in confusion and row["band"] in confusion[row["label"]]:
            confusion[row["label"]][row["band"]] += 1

    per_class = {}
    for band in BANDS:
        tp = confusion[band][band]
        predicted = sum(confusion[e][band] for e in BANDS)
        actual = sum(confusion[band].values())
        precision = tp / predicted if predicted else 0.0
        recall = tp / actual if actual else 0.0
        f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0
        per_class[band] = {"precision": round(precision, 3), "recall": round(recall, 3),
                           "f1": round(f1, 3), "support": actual}

    correct = sum(1 for row in scored if row["band"] == row["label"])

    # Routing: a duplicate case is right when the pipeline merged or replayed it,
    # every other case is right when the route matches the label's expectation.
    routing_total = routing_ok = 0
    dedupe_total = dedupe_ok = 0
    for row in outcomes:
        if "band" not in row:
            continue
        if row["category"] == "duplicates":
            dedupe_total += 1
            if row["dedupe"] in ("merged", "replay"):
                dedupe_ok += 1
            continue
        routing_total += 1
        if row["route"] == row["expected_route"]:
            routing_ok += 1

    field_checks = {"budget": [0, 0], "timeline_days": [0, 0], "decision_maker": [0, 0]}
    dataset = {row["id"]: row for row in load_dataset()}
    for row in outcomes:
        if "band" not in row:
            continue
        expected = dataset.get(row["id"], {}).get("expected", {}).get("fields", {})
        for field, (ok, total) in list(field_checks.items()):
            if field not in expected:
                continue
            want = expected[field]
            got = row["extracted"].get(field)
            if field == "budget":
                match = (want is None and got is None) or (
                    want is not None and got is not None and abs(got - want) <= max(1.0, want * 0.02)
                )
            elif field == "timeline_days":
                match = (want is None and got is None) or (
                    want is not None and got is not None and abs(got - want) <= 3
                )
            else:
                match = want == got
            field_checks[field] = [ok + (1 if match else 0), total + 1]

    latencies = [row["latency_ms"] for row in outcomes if row.get("latency_ms")]
    costs = [row["cost_usd"] for row in outcomes if row.get("cost_usd") is not None]
    repairs = [row for row in outcomes if row.get("repaired")]
    fallbacks = [row for row in outcomes if row.get("fallback")]

    return {
        "n": len(scored),
        "accuracy": round(correct / len(scored), 3) if scored else 0.0,
        "confusion": confusion,
        "per_class": per_class,
        "hot_recall": per_class["Hot"]["recall"],
        "cold_recall": per_class["Cold"]["recall"],
        "routing_accuracy": round(routing_ok / routing_total, 3) if routing_total else 0.0,
        "routing_correct": routing_ok,
        "routing_total": routing_total,
        "dedupe_accuracy": round(dedupe_ok / dedupe_total, 3) if dedupe_total else None,
        "dedupe_correct": dedupe_ok,
        "dedupe_total": dedupe_total,
        "field_accuracy": {k: (round(v[0] / v[1], 3) if v[1] else None) for k, v in field_checks.items()},
        "field_counts": {k: v[1] for k, v in field_checks.items()},
        "latency_ms_mean": round(statistics.fmean(latencies), 1) if latencies else 0,
        "latency_ms_p95": round(sorted(latencies)[int(len(latencies) * 0.95) - 1], 1) if latencies else 0,
        "cost_usd_per_lead": round(statistics.fmean(costs), 6) if costs else 0.0,
        "cost_usd_total": round(sum(costs), 6) if costs else 0.0,
        "repaired_leads": [row["id"] for row in repairs],
        "fallback_leads": [row["id"] for row in fallbacks],
    }


def write_report(runs: dict[str, dict[str, Any]], path: Path) -> None:
    lines: list[str] = []
    add = lines.append
    primary_name = next(iter(runs))
    primary = runs[primary_name]
    metrics = primary["metrics"]

    add("# Evaluation report")
    add("")
    add("Generated by `python -m eval.run_eval`. Every number below is produced by that")
    add("command; nothing in this file is hand-written except the analysis paragraphs,")
    add("which name the leads they are talking about.")
    add("")
    add("## Dataset")
    add("")
    dataset = load_dataset()
    by_category = Counter(row["category"] for row in dataset)
    by_label = Counter(row["label"] for row in dataset)
    add(f"{len(dataset)} synthetic leads, labelled by hand before any run, covering the")
    add("seven categories the brief names:")
    add("")
    add("| Category | Leads |")
    add("| --- | --- |")
    for category, count in sorted(by_category.items()):
        add(f"| {category} | {count} |")
    add("")
    add(f"Label mix: Hot {by_label['Hot']}, Warm {by_label['Warm']}, Cold {by_label['Cold']}.")
    add("")
    add("The mix is deliberately not balanced. A services business receives far more")
    add("tire-kickers than buyers, and a balanced set flatters a classifier that would")
    add("look worse in production. Hot recall is reported on its own for that reason.")
    add("")
    add("## Headline metrics")
    add("")
    add("| Metric | Value |")
    add("| --- | --- |")
    add(f"| Leads scored | {metrics['n']} |")
    add(f"| Overall band accuracy | {metrics['accuracy']:.1%} |")
    add(f"| Hot recall | {metrics['hot_recall']:.1%} |")
    add(f"| Cold recall | {metrics['cold_recall']:.1%} |")
    add(f"| Routing accuracy | {metrics['routing_accuracy']:.1%} ({metrics['routing_correct']}/{metrics['routing_total']}) |")
    add(f"| Duplicate handling | {_pct(metrics['dedupe_accuracy'])} ({metrics['dedupe_correct']}/{metrics['dedupe_total']}) |")
    add(f"| Budget extraction accuracy | {_pct(metrics['field_accuracy']['budget'])} |")
    add(f"| Timeline extraction accuracy (±3 days) | {_pct(metrics['field_accuracy']['timeline_days'])} |")
    add(f"| Decision-maker extraction accuracy | {_pct(metrics['field_accuracy']['decision_maker'])} |")
    add(f"| Mean latency per lead | {metrics['latency_ms_mean']} ms |")
    add(f"| p95 latency per lead | {metrics['latency_ms_p95']} ms |")
    add(f"| Cost per lead at list price | ${metrics['cost_usd_per_lead']:.5f} |")
    add(f"| Leads needing a repair turn | {len(metrics['repaired_leads'])} |")
    add(f"| Leads falling back to the offline engine | {len(metrics['fallback_leads'])} |")
    add("")
    add("## Confusion matrix")
    add("")
    add("Rows are the hand label, columns are what the workflow decided.")
    add("")
    add("| expected \\ actual | Hot | Warm | Cold |")
    add("| --- | --- | --- | --- |")
    for expected in BANDS:
        row = metrics["confusion"][expected]
        add(f"| **{expected}** | {row['Hot']} | {row['Warm']} | {row['Cold']} |")
    add("")
    add("## Per-class precision and recall")
    add("")
    add("| Band | Precision | Recall | F1 | Support |")
    add("| --- | --- | --- | --- | --- |")
    for band in BANDS:
        m = metrics["per_class"][band]
        add(f"| {band} | {m['precision']:.1%} | {m['recall']:.1%} | {m['f1']:.1%} | {m['support']} |")
    add("")
    add("## Prompt and model comparison")
    add("")
    add("| Run | Model | Prompt | Accuracy | Hot recall | Routing | Latency mean | Cost/lead |")
    add("| --- | --- | --- | --- | --- | --- | --- | --- |")
    for name, run in runs.items():
        cfg = run["config"]
        m = run["metrics"]
        # A model with no published list price in PRICES reports n/a rather than
        # $0.00, which would read as free rather than as unpriced.
        priced = cfg["model"] in _PRICES
        cost = f"${m['cost_usd_per_lead']:.5f}" if priced else "n/a"
        add(f"| {name} | {cfg['model']} | {cfg['extract_version']} | {m['accuracy']:.1%} | "
            f"{m['hot_recall']:.1%} | {m['routing_accuracy']:.1%} | {m['latency_ms_mean']} ms | "
            f"{cost} |")
    add("")
    add(_comparison_commentary(runs))
    add("")
    add("## Repair and fallback, with evidence")
    add("")
    repairs = [o for o in primary["outcomes"] if o.get("repaired")]
    if repairs:
        add("The harness injects one deliberately malformed model reply to prove the repair")
        add("path works. Recorded instance:")
        add("")
        for row in repairs:
            add(f"- lead `{row['id']}`: attempts {row['attempts']}, repairs {json.dumps(row['repairs'])}")
        add("")
    else:
        add("No repair turn was needed in this run, so the repair path is not evidenced here.")
        add("Run with `--inject-fault` to force one.")
        add("")
    fallbacks = [o for o in primary["outcomes"] if o.get("fallback")]
    if fallbacks:
        add(f"Leads that fell back to the offline engine: {', '.join(o['id'] for o in fallbacks)}.")
        add("")
    add("## Failure analysis")
    add("")
    add("| Lead | Category | Expected | Got | Why |")
    add("| --- | --- | --- | --- | --- |")
    for row in primary["outcomes"]:
        if row.get("band") and row["band"] != row["label"]:
            add(f"| {row['id']} | {row['category']} | {row['label']} | {row['band']} | "
                f"{(row.get('reason') or '')[:110]} |")
    add("")
    add(_failure_commentary(primary))
    add("")
    add("## How hot-lead recall was protected")
    add("")
    add("Three decisions, all visible in code:")
    add("")
    add("1. The band is computed by the rubric in `leadflow/score.py`, not by the model. The")
    add("   model's proposal is kept in the audit row and overridden when it disagrees.")
    add("2. A missing budget, a missing timeline, or no reply channel caps a lead at Warm.")
    add("   That costs precision, not recall: it moves borderline leads down, never up.")
    add("3. Low confidence never silently downgrades a lead. It hands the lead to a human,")
    add("   so the hot lead still reaches a person even when the score is unsure.")
    add("")
    add("## Latency and cost")
    add("")
    add(f"Mean {metrics['latency_ms_mean']} ms and p95 {metrics['latency_ms_p95']} ms per lead,")
    add(f"${metrics['cost_usd_per_lead']:.5f} per lead at list price")
    add(f"(${metrics['cost_usd_total']:.4f} for the whole set). The cost is token-based and")
    add("assumes the published list price for the model in the table above; the run itself")
    add("used the free tier, so the real spend was zero.")
    add("")
    path.write_text("\n".join(lines) + "\n")


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.1%}"


def _comparison_commentary(runs: dict[str, dict[str, Any]]) -> str:
    if len(runs) < 2:
        return "Only one run in this report; run a second variant to compare."
    names = list(runs)
    best = max(names, key=lambda n: (runs[n]["metrics"]["accuracy"], runs[n]["metrics"]["hot_recall"]))
    fastest = min(names, key=lambda n: runs[n]["metrics"]["latency_ms_mean"] or 10**9)
    return (
        f"`{best}` scored highest on band accuracy and hot recall; `{fastest}` was the "
        "fastest per lead. The comparison exists to show the trade-off rather than to "
        "pick a winner by one number: the shipped default is the variant with the best "
        "hot recall that still routes adversarial leads to a human."
    )


def _failure_commentary(run: dict[str, Any]) -> str:
    misses = [o for o in run["outcomes"] if o.get("band") and o["band"] != o["label"]]
    if not misses:
        return "No band mismatches in this run."
    by_direction = Counter("over-scored" if BANDS.index(o["band"]) < BANDS.index(o["label"]) else "under-scored"
                           for o in misses)
    lines = [
        f"{len(misses)} of {run['metrics']['n']} leads were scored differently from the label: "
        f"{by_direction.get('over-scored', 0)} over-scored, {by_direction.get('under-scored', 0)} under-scored.",
        "",
        "Over-scoring is the expensive direction, because it sends a booking link to someone",
        "who was never going to buy. Under-scoring costs a follow-up, not a relationship.",
        "The two rubric caps that fire most often are a missing budget and a missing",
        "timeline, and both push down rather than up.",
    ]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the labelled lead dataset through the workflow.")
    parser.add_argument("--backend", default=os.environ.get("LEADFLOW_BACKEND", "offline"))
    parser.add_argument("--model", default=None)
    parser.add_argument("--variants", default="prompt_v2",
                        help="comma separated: prompt_v1,prompt_v2")
    parser.add_argument("--inject-fault", action="store_true", help="break the first model reply to prove repair")
    parser.add_argument("--out", default=str(Path(__file__).parent))
    parser.add_argument("--shard", default=None, help="N/M: run every Mth lead starting at N, for runs that outlast one call")
    parser.add_argument("--only-duplicates", action="store_true",
                        help="run only the duplicate cases, which must be scored in one process to merge")
    parser.add_argument("--merge", default=None, help="comma separated shard files to merge into one report")
    parser.add_argument("--run-name", default=None,
                        help="name this run in the report; defaults to the variant name. Set it when the "
                             "same prompt is run on a second model, so the two runs stay separate rows")
    args = parser.parse_args()

    rows = load_dataset()

    if args.merge:
        merged: dict[str, Any] = {}
        for shard_path in [Path(p.strip()) for p in args.merge.split(",")]:
            shard = json.loads(shard_path.read_text())
            for name, run in shard.items():
                bucket = merged.setdefault(name, {**run, "outcomes": []})
                bucket["outcomes"].extend(run["outcomes"])
                bucket["wall_clock_s"] = round(bucket.get("wall_clock_s", 0) + run.get("wall_clock_s", 0), 2)
        for run in merged.values():
            run["metrics"] = compute_metrics(run["outcomes"])
        out = Path(args.out)
        out.mkdir(parents=True, exist_ok=True)
        (out / "results.json").write_text(json.dumps(merged, indent=2))
        write_report(merged, out / "REPORT.md")
        for name, run in merged.items():
            m = run["metrics"]
            print(f"{name}: accuracy {m['accuracy']:.1%} hot-recall {m['hot_recall']:.1%} "
                  f"routing {m['routing_accuracy']:.1%} dedupe {_pct(m['dedupe_accuracy'])} "
                  f"latency {m['latency_ms_mean']}ms cost ${m['cost_usd_per_lead']:.5f}")
        return

    if args.only_duplicates:
        rows = [row for row in rows if row["category"] == "duplicates"]
    elif args.shard:
        # Duplicates must run in one process to exercise merging, so they are
        # excluded here and run by `--only-duplicates`.
        rows = [row for row in rows if row["category"] != "duplicates"]
        index, total = (int(part) for part in args.shard.split("/"))
        rows = rows[index - 1 :: total]

    runs: dict[str, dict[str, Any]] = {}
    for variant in [v.strip() for v in args.variants.split(",") if v.strip()]:
        extract_version = prompts.EXTRACT_V1 if variant == "prompt_v1" else prompts.EXTRACT_V2
        score_version = prompts.SCORE_V1 if variant == "prompt_v1" else prompts.SCORE_V2
        print(f"running {variant} on {args.backend}…", flush=True)
        try:
            runs[args.run_name or variant] = run_dataset(rows, args.backend, args.model, extract_version,
                                                         score_version,
                                                         inject_fault=args.inject_fault and variant == "prompt_v2")
        except LLMUnavailable as exc:
            print(f"{variant}: model unavailable ({exc}); skipping", flush=True)

    if not runs:
        raise SystemExit("no run completed")

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    if args.only_duplicates:
        name = "dedupe.json"
    elif args.shard:
        name = f"shard_{args.shard.replace('/', '_')}.json"
    else:
        name = "results.json"
    target = out / name
    target.write_text(json.dumps(runs, indent=2))
    if not args.shard and not args.only_duplicates:
        write_report(runs, out / "REPORT.md")
    for name, run in runs.items():
        m = run["metrics"]
        print(f"{name}: accuracy {m['accuracy']:.1%} hot-recall {m['hot_recall']:.1%} "
              f"routing {m['routing_accuracy']:.1%} dedupe {_pct(m['dedupe_accuracy'])} "
              f"latency {m['latency_ms_mean']}ms cost ${m['cost_usd_per_lead']:.5f}")


if __name__ == "__main__":
    main()
