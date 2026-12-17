# Prompt pack

Every prompt is a file with a version in its name. A run records the version it
used in the audit row, so a score can always be traced to the words that produced
it.

| File | Version | Used for | Notes |
| --- | --- | --- | --- |
| `extract.v1.md` | v1 | baseline comparison | Deliberately thin: no schema, no safety rules. It is the control in the A/B run, not a candidate for production. |
| `extract.v2.md` | v2 | production extraction | Adds the output contract, null-not-guess rules, timeline conversion, injection and sensitive handling, and a worked example. |
| `score.v1.md` | v1 | baseline comparison | "Say Hot, Warm or Cold" with no rubric. |
| `score.v2.md` | v2 | production scoring | Rubric-anchored, caps a lead without budget or timeline, refuses to reward an injection attempt, defines confidence. |
| `repair.md` | v1 | retry path | Sent as the second attempt with the validator's error list. |
| `schemas/extraction.v2.json` | v2 | contract | The JSON Schema every extraction must satisfy. |

## Design notes

**Why a schema at all.** The workflow's later decisions (score, routing, message
templates) read named fields. A model that returns prose, or a budget as
"around eight grand", cannot be stored without guessing, and guessing is what the
brief forbids. The schema makes "I could not extract this" a valid answer
(`null`) instead of an invented one.

**Why v2 is longer than v1.** v1 is a fair control: it is what a careful engineer
writes in five minutes. The A/B run in `eval/REPORT.md` shows what the extra
rules buy, and where they still fail.

**Why the repair prompt repeats the contract.** The first failure is usually a
missing key, not a misunderstanding of the lead. Repeating the contract and the
exact errors fixes it in one round trip, which is cheaper than a longer initial
prompt for every lead.

**Why the score prompt still exists when the rubric is code.** The model supplies
the reason and the confidence; the code supplies the band. When they disagree the
code wins and the override is recorded. That keeps the score reproducible and
still gives a human a readable sentence to judge.
