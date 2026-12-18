# Reflection

Half a page on what this build is, what it is not, and what I would do next.

**The honest number.** 88.2% band accuracy and 80% hot recall over 34 synthetic
leads. That is a demonstration that the pipeline holds together, not a production
claim: 34 leads is enough to expose the failure modes and far too few to estimate a
rate. The label set is also mine, which is the same weakness as marking my own exam.
The number I trust most is the comparison, because both models saw the same leads:
the same 88.2% accuracy, but hot recall fell from 80% to 60% on the newer, faster
model. Same score, materially worse at the thing the business cares about. That is
why the slower model ships, and it is a result I would not have predicted.

**What the failures taught me.** Most of the eleven repair turns came from one
field: `service_interest` returned as free text ("AI automation") instead of the
schema's enum ("ai_automation"). Cheap to fix with a tighter prompt, and worth
fixing, because every repair turn is a second model call on a rate-limited free
tier. The two leads that fell back to the offline engine were both long, rambling
messages. The offline engine is honest about what it cannot do, which is why it is a
fair baseline rather than a straw man: 70.6% accuracy and 20% hot recall.

**Cost and latency.** About 4.1 seconds per lead end to end at a mean, 5.8 seconds at
p95, and $0.00020 per lead at list price. Latency is two model calls plus SQLite;
the free tier's rate limit, not the model, is what makes a 34-lead run take minutes.
In production the whole thing is under a second of compute per lead and the binding
constraint is the provider's quota, which argues for batching and a queue rather
than a synchronous webhook.

**What I would do next, in order.** First, a real Instagram integration: the payload
shapes are already Meta's, so this is an app review and a signature check, not a
rewrite. Second, replace the booking stub with a calendar API, because "here is a
slot that does not exist" is the one failure the templates cannot prevent. Third,
the feedback loop: every handover decision is a label, and a monthly re-labelling of
a sample would tell us whether the rubric still matches what sales believes. Fourth,
Postgres and a queue, so a webhook storm does not serialise on a single SQLite
writer.

**What I would defend.** The score is computed in code, not by the model. The model
writes the reason and the confidence; the rubric decides the band, and when they
disagree the disagreement is recorded. That is the difference between a system whose
decisions can be argued with and one that can only be described. I would also defend
handing over at low confidence rather than messaging: a human reading a lead costs
minutes, a confidently wrong booking link costs the relationship.

**What is missing.** The demo is honest but small: Instagram is simulated, messages
are logged rather than sent, and the hosted page is a recording of one run because I
could not get a Python process hosted for free without adding an account to someone
else's name. The evaluation compares two models on one prompt pair, not the space of
prompts. And there is no load test, so the latency figures are per lead on an idle
machine.
