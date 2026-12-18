# Mini PRD: Leadflow

A one-page product definition for the workflow in this repository. The brief asked
for 1–2 pages; this is the shortest version that still says who it is for, what is
automated, what is not, and how anyone would know it worked.

## The problem

A services business gets enquiries from Instagram and its website. Today a person
reads each one, judges how promising it is, copies the details into a sheet, and
decides who to chase. Three things go wrong with that:

- **Speed.** A hot lead that waits until someone checks Instagram is often already
  talking to a competitor. Response time is the variable the buyer notices most.
- **Consistency.** Two people reading the same message disagree about whether it is
  worth a call, and neither can say why afterwards.
- **Loss.** Enquiries that arrive as a DM and again as a form become two rows, or
  one row that overwrites the other, and nobody notices.

## Who it is for

| User | What they need from it |
| --- | --- |
| **Sales lead (owner of the pipeline)** | Every enquiry in one queue, ordered by how much it deserves attention, with the reason attached. Nothing invented in the reply. |
| **Founder or practice head** | Confidence that a hot lead reached a person within minutes, and a number for how often that happened. |
| **The lead themselves** | A fast, specific, honest reply. One question if one is genuinely needed, not an interrogation. |
| **The person picking up a handover** | The whole story: what was said, what was extracted, why it scored as it did, and what has already been sent. |

## What is automated, and what is not

**Automated, end to end:**

1. Capture from four entry points: Instagram DM, Instagram comment, Instagram lead
   form, website form.
2. Normalise to one record, with a stable event id per message.
3. De-duplicate across channels on email, phone, handle, and name plus company.
4. Extract the fields a salesperson needs, validated against a JSON Schema, with a
   repair turn and a deterministic fallback.
5. Score Hot, Warm or Cold against a written rubric, with a reason, a confidence
   value and the signals that fired.
6. Route: a booking message for Hot, one clarifying question or a follow-up for
   Warm, park for Cold.
7. Write the audit row that explains the decision.

**Deliberately not automated:**

- **Sensitive messages.** Complaints, legal threats, abuse, refund demands and any
  request for a human go to a person immediately, before scoring, because a wrong
  template here is worse than a slow reply.
- **Low confidence.** Below 0.55 the lead is handed over rather than messaged. The
  cost is human time; the alternative is a confidently wrong booking link.
- **Anything the model would have to invent.** Prices, availability, delivery dates
  and commitments come from stored facts or not at all.
- **Negotiation.** The workflow ends at a booked consultation. Everything after that
  is a person's job.
- **The score itself.** The model proposes a band and writes the reason; the rubric
  in code decides. A score that cannot be reproduced is not a score.

## Success metrics

| Metric | Definition | Target | Where it comes from |
| --- | --- | --- | --- |
| **Speed-to-lead** | Median minutes from webhook receipt to first automated reply | under 2 minutes | `received_at` → `messages.ts` |
| **Hot-lead capture rate** | Share of hand-labelled hot leads that get a booking message or a handover | 95% or better | evaluation harness, hot recall plus handover rate |
| **Handover acceptance rate** | Share of human handovers the sales team accepts as worth their time | 60% or better | handovers table, once a decision is recorded |
| **Over-scoring rate** | Share of leads that got a higher band than a human would give | under 5% | periodic re-labelling of a sample |
| **Cost per lead** | Model cost per processed lead at list price | under $0.001 | audit rows |
| **Duplicate rate** | Share of stored leads that are a second copy of an existing person | 0 | identities table |

The first two are the ones worth arguing about. Hot-lead capture is the metric the
business is actually buying, and it is the one the evaluation report leads with.

## Risks, and what holds them down

| Risk | What is in place |
| --- | --- |
| **A prompt injection turns a cold lead hot** | Lead text is passed as data, injection is a flag, the band comes from the rubric in code, and flagged leads go to a person. Tested on six adversarial leads in the dataset. |
| **A follow-up invents a price or a date** | Templates insert stored fields only; the booking slot and meeting link come from a stub, never from the model. |
| **The same person is chased twice** | Identity keys with a unique index, plus an idempotency key per webhook so a replay returns the first answer and writes nothing. |
| **The model is down or rate-limited** | Retry with backoff, one repair turn, then the deterministic offline engine, with the failure written to the error queue. Two of 34 leads took that path in the evaluation. |
| **The lead is harassed** | Two automated messages per lead, maximum; opt-out is immediate, permanent and checked before every send. |
| **Personal data leaks into logs** | Synthetic data only in this repository; production would store masked text in the audit row and keep the original behind CRM access control. |
| **The score drifts from what sales believes** | Every handover decision is a label. Re-labelling a sample each month is the feedback loop; the rubric is a file, so a change is reviewable. |

## What is out of scope

Real Instagram API access (needs Meta business approval, so the payloads are
replayed), real email or WhatsApp delivery (logged), a live calendar (a stub
booking link), and authentication. Each is a seam with one obvious swap: an
adapter, a sender, a calendar client, a session.

## How it would be judged

Not by the accuracy number. 88% on 34 synthetic leads is a demonstration, not a
production claim. It would be judged by whether a hot lead reaches a person fast,
whether the reason attached to a score holds up when someone reads it, and whether
the system knows when to stop and hand over.
