# Leadflow: agentic lead capture, qualification, scoring and routing

An end-to-end workflow for a services business that receives enquiries from
Instagram and its website. It captures a lead, extracts the facts a salesperson
needs, stores it once even if the same person writes twice, scores it Hot, Warm or
Cold against a written rubric, and then acts: books a consultation for a hot
lead, asks a warm lead the one question that would change the score, parks a cold
one, and hands anything sensitive or uncertain to a human.

Everything runs offline with no key. With a Gemini key it runs the same code path
with a real model, which is how the evaluation report was produced.

```
Instagram DM / comment / lead form ─┐
                                    ├─> normalise ─> de-duplicate ─> qualify ─> store ─> score ─> act
Website contact form ───────────────┘        (identity keys)      (schema-validated   (SQLite)  (rubric)  (booking /
                                                                    extraction with                        follow-up /
                                                                    repair and retry)                      nurture /
                                                                                                           human)
```

The diagram in `docs/workflow-diagram.svg` shows the same flow with the failure
paths and the audit trail. `docs/prd.md` is the one-page product definition and
`docs/reflection.md` is the honest account of what this is not.

**Hosted page:** <https://ursthakurmahesh.github.io/leadflow/> shows the dashboard
from one real run, inlined so it needs no server: four leads with their extraction,
band, reason, confidence, messages and audit rows, all clickable. It is a recording,
not a live service, and it says so on the page. For the live thing, run
`python3 -m leadflow.server` and POST to it, which is the same code path.

**Demo video:** [`docs/demo.mp4`](docs/demo.mp4), four minutes, no audio track. It walks one
Hot, one Warm, one Cold and one adversarial lead end to end, posts a live webhook from the
dashboard, and states the evaluation result. It is committed here rather than hosted, so the
link cannot rot.

## Quick start

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt

# 1. replay a hot lead through the whole workflow, printing every stage
python3 -m leadflow.cli replay --case hot

# 2. run the 34-lead evaluation set and write the report
python3 -m eval.run_eval --backend offline --variants prompt_v2

# 3. same, with a real model
export GEMINI_API_KEY=...        # free tier is enough
python3 -m eval.run_eval --backend gemini --variants prompt_v2 --inject-fault

# 4. serve the webhook simulator and the dashboard
python3 -m leadflow.server       # http://127.0.0.1:8000
```

No key needed for step 1 or 2: the deterministic offline engine is a real
backend, not a stub, and the evaluation report shows what it scores.

## How it works

**Capture** (`leadflow/normalize.py`). Three Instagram entry points (DM, comment,
lead form) and the website form, each turned into one `NormalizedLead`. Each lead
carries a stable `source_event_id`, which is what makes a replayed webhook safe.

**Qualify** (`leadflow/llm.py`, `leadflow/prompts/`). The message goes to a model
with the `extract.v2` prompt and must come back as an object that validates
against `prompts/schemas/extraction.v2.json`. A malformed reply gets one repair
turn that carries the validator's exact errors; a model that cannot be reached
falls back to the offline engine and writes a row to the error queue. The
extractor is told to return `null` rather than guess, and to treat text inside the
lead as data: an injection attempt is a flag, not an instruction.

**Store** (`leadflow/store.py`). SQLite, six tables: leads, identities, activity,
audit, messages, handovers, errors, plus an idempotency table. Two mechanisms do
the data-quality work:

- *De-duplication.* Every lead contributes identity keys (email, phone, Instagram
  handle, and name+company). A unique index on those keys means the same person
  from two channels resolves to one record; the merge is written to the activity
  log with the key that matched.
- *Idempotency.* A webhook key maps to the response already produced for it, so a
  replayed payload returns the first answer and creates nothing.

**Score** (`leadflow/score.py`). Six weighted signals, three bands, and caps that
only ever move a lead down. The model proposes a band and a reason; the rubric
computes the band; when they disagree the rubric wins and the override is stored.
The rubric is in `docs/scoring-rubric.md`.

**Act** (`leadflow/act.py`). Hot goes to a booking message with a consultation
slot and a meeting link; Warm gets the clarifying questions the extractor wrote,
or a personalised follow-up; Cold is parked or put into nurture with no message;
sensitive, injected, over-messaged or low-confidence leads are handed to a queue.
Messages are templates that insert only stored facts, and the automated-message
cap is enforced per lead.

**Audit.** Every stage writes a row with the input, the model output, the
decision, the action, the model name, the prompt version, the latency and the
cost. That is the answer to "why did this lead get this score".

## The evaluation

`eval/dataset.jsonl` holds 34 hand-labelled leads across the seven categories the
brief names: clearly hot, clearly warm, clearly cold, ambiguous, duplicates,
adversarial and noisy. `eval/run_eval.py` runs the whole workflow over them and
writes `eval/results.json` and `eval/REPORT.md` with the confusion matrix,
per-class precision and recall, hot-lead recall, extraction accuracy, routing and
duplicate correctness, latency, cost per lead, a prompt/model comparison and a
failure analysis.

Two things in the harness are there on purpose:

- `--inject-fault` breaks the first model reply so the repair path is exercised
  and recorded, rather than asserted.
- `LEADFLOW_CACHE=<file>` records model replies and replays them, so a re-run of
  the same dataset is instant and reproducible, and a long run can continue after
  an interruption.

## Running the harness

`eval/run_eval.py` is the only entry point; every number in `eval/REPORT.md`
comes out of it. The flags that matter:

| Flag | What it does |
| --- | --- |
| `--backend offline\|gemini` | Which engine runs the model steps. `offline` needs no key. |
| `--model NAME` | Model id, e.g. `gemini-3.1-flash-lite-preview`. |
| `--variants prompt_v1,prompt_v2` | Which prompt versions to run, one after another, into one report. This is the prompt comparison row. |
| `--run-name NAME` | Name this run in the report. Set it when the same prompt runs on a second model, so the two runs stay separate rows in the comparison table. |
| `--inject-fault` | Breaks the first model reply so the repair turn is exercised and recorded in the report. |
| `--shard N/M` | Runs every Mth lead starting at N, and writes `eval/shard_N_M.json`. For runs longer than one work window. Shards exclude the duplicate cases on purpose. |
| `--only-duplicates` | Runs just the three duplicate leads, in one process, so merging and idempotency are actually exercised. Writes `eval/dedupe.json`. |
| `--merge a.json,b.json,...` | Merges shard files into `eval/results.json` and regenerates `eval/REPORT.md`. |

`LEADFLOW_CACHE=eval/.model_cache.jsonl` turns on the response cache: model
replies are recorded and replayed, so a second run of the same dataset finishes in
seconds instead of minutes, and an interrupted run continues where it stopped.
The cache committed here holds the replies behind the numbers in `eval/REPORT.md`.

A full run on the free tier takes longer than a single shell call because the API
rate-limits at roughly 7 to 10 requests a minute. The sequence that works:

```bash
export GEMINI_API_KEY=...
export LEADFLOW_CACHE=eval/.model_cache.jsonl

python3 -m eval.run_eval --backend gemini --model gemini-3.1-flash-lite-preview --variants prompt_v2 --shard 1/4
python3 -m eval.run_eval --backend gemini --model gemini-3.1-flash-lite-preview --variants prompt_v2 --shard 2/4
python3 -m eval.run_eval --backend gemini --model gemini-3.1-flash-lite-preview --variants prompt_v2 --shard 3/4
python3 -m eval.run_eval --backend gemini --model gemini-3.1-flash-lite-preview --variants prompt_v2 --shard 4/4
python3 -m eval.run_eval --backend gemini --model gemini-3.1-flash-lite-preview --variants prompt_v2 --only-duplicates

python3 -m eval.run_eval --merge eval/shard_1_4.json,eval/shard_2_4.json,eval/shard_3_4.json,eval/shard_4_4.json,eval/dedupe.json
```

Model notes for this key, recorded so the next person does not rediscover them:
`gemini-2.5-flash` answers 404 "no longer available to new users";
`gemini-flash-latest` answers "experiencing high demand"; `gemini-3.1-flash-lite-preview`
and `gemini-3-flash-preview` both work. The backend sets
`thinkingConfig.thinkingBudget = 0` for extraction, which takes a call from about
3 s to about 1 s, and drops that field automatically if a model rejects it.

## Tests

The suite runs on the standard library plus `pytest`. No key, no network, no
database file left behind: every test gets its own SQLite store in a temp
directory, and the model is a scripted stand-in with the same `generate` method a
real backend has.

```bash
pip install -r requirements-dev.txt
pytest                      # 84 tests, well under a second
```

| File | What it pins down |
| --- | --- |
| `conftest.py` | The fixtures: a throwaway SQLite store per test, the scripted model backend, and a schema-valid extraction to vary. It sits at the repository root so `pytest` needs no install step. |
| `tests/test_normalize.py` | The four source shapes (Instagram DM, comment, lead form, website form), the stable `source_event_id`, and the payloads that should be refused. |
| `tests/test_contracts.py` | The extraction contract, then the loop around the model call: required fields, enums, the email pattern, prose instead of JSON, the string-to-number repairs, one repair turn carrying the validator's errors, giving up after two bad replies, an unreachable model, and the cost arithmetic. |
| `tests/test_store.py` | The SQLite round trip: structured and JSON columns, the unique identity key, idempotent replays, the message key, audit, handover and error rows. |
| `tests/test_routing.py` | The rubric and the route: the 15-point hot lead, the guardrail caps, the budget floor, the confidence bounds, the model/rubric reconcile, then booking, clarify, follow-up, nurture, park, opt-out, the sensitive and injection handovers, the message cap, and templates that only insert stored facts. |
| `tests/test_pipeline.py` | The whole workflow end to end with the model stubbed: a hot lead through every stage, the audit order, an idempotent replay, a cross-channel merge, a name-and-company merge flagged for review, the fallback when the model dies, the repair path, the rubric overriding the model, the leads that must never be messaged, and the functions the webhook server and the hosted page call. |
| `tests/test_status.py` | The status machine: the allowed path, a skipped stage refused, and an opted-out lead that cannot move again. |

The tests are meant to fail when the behaviour changes, so they were checked
against deliberate breakage: raising the hot threshold, removing the injection
handover, and dropping the unique index on identity keys each turn the suite red.

## Stack, and why

| Choice | Why |
| --- | --- |
| Python 3.10, standard library plus `jsonschema` | The workflow is data plumbing and validation. Few dependencies means a reviewer can run it in a minute. |
| SQLite | The brief accepts it, and it needs no credentials, so `git clone && python3 -m leadflow.cli replay` works. Postgres would add a setup step for a reviewer for no gain at this size. |
| Direct HTTP to the Gemini API | One `urllib` call, no SDK, so the retry, repair and fallback logic is visible in this repository rather than hidden in a client library. |
| JSON Schema, not a framework | The contract is a file a reviewer can read, and it is the same file the prompt points at. |
| Rubric in code, reason from the model | A score that cannot be reproduced is not a score. The model contributes language and confidence; the code owns the band. |
| No workflow tool (n8n, LangGraph) | The interesting requirements are de-duplication, idempotency, repair and guardrails. A visual workflow would hide exactly the parts being graded. |

Model: `gemini-3.1-flash-lite-preview` by default (fast, clean JSON on a free
tier). The evaluation report compares it against `gemini-3.5-flash-lite` on the
same prompt and the same 34 leads: **the same 88.2% band accuracy, but hot recall
falls from 80% to 60% and routing from 71% to 55%**, in exchange for 2.75 s per
lead instead of 4.07 s. Hot recall is the number that matters most to a services
business, so the slower model ships. Two other models this key could not use:
`gemini-2.5-flash` answers 404 "no longer available to new users", and
`gemini-3-flash-preview` ran out its free-tier daily quota partway through a
comparison run.

## Assumptions

The brief leaves several things open. These are the choices, and why:

- **Message cap:** two automated messages per lead. Enough to ask a question and
  follow up once; beyond that a person should be talking.
- **Clarifying questions:** at most two, and only about budget, timeline or
  authority, because those are the only answers that change the band.
- **Confidence floor:** 0.55. Below it the lead goes to a human rather than a
  template, which protects hot-lead recall at the cost of some human time.
- **Engagement floor:** $3,000. A stated budget below it still scores, just not
  the top points for budget.
- **Booking:** the consultation slot and the meeting link come from a stub in
  `act.py`, never from the model, because inventing availability is the exact
  failure the brief warns about. Swapping in a calendar API is a one-function
  change.
- **Opt-out:** honoured immediately and permanently; the lead moves to
  `Opted-out` and no message is generated.
- **Personal data:** synthetic only. Logs store the message text because the
  audit trail requires it; a production build would store a masked form and keep
  the original in the CRM behind access control.

## What is simulated

Instagram's real API needs business approval, so the three entry points are
replayed as webhook payloads in the shape Meta sends (`leadflow/cli.py` has the
samples, and `leadflow/server.py` accepts live POSTs at
`/webhook/instagram` and `/webhook/website`). Email and WhatsApp delivery are
logged rather than sent. The database, the de-duplication, the idempotency, the
validation, the retry and repair, the scoring and the routing are real.

## Layout

```
leadflow/
  normalize.py   source adapters -> one record shape
  schema.py      JSON Schema, validation, cheap repairs
  llm.py         Gemini + offline backends, retry/repair/fallback, response cache
  prompts/       versioned prompt pack and the extraction schema
  store.py       SQLite: leads, identities, activity, audit, messages, handovers, errors
  score.py       rubric, confidence, reconciliation
  act.py         routing, message templates, caps, handover queues
  pipeline.py    orchestration for one lead
  cli.py         replay a sample lead, run one payload from a file
  server.py      webhook simulator and dashboard
eval/
  dataset.jsonl  34 labelled leads
  run_eval.py    harness -> results.json + REPORT.md
  REPORT.md      the evaluation report
docs/
  workflow-diagram.svg, scoring-rubric.md, prd.md, reflection.md
tests/
  the suite described above
conftest.py      shared fixtures, at the root so pytest needs no install step
```

## Limitations

- Instagram is simulated. Real approval and a signed webhook are the next step.
- One model provider. The comparison covers two models and two prompt versions,
  not three vendors.
- No live calendar. The booking step produces a message and a stub link.
- SQLite is single-writer. Fine for the volume here; Postgres is the swap for
  concurrency, and `store.py` is the only file that would change.
- The dataset is synthetic and small. 34 leads is enough to show the failure
  modes, not enough to claim a production accuracy figure.
