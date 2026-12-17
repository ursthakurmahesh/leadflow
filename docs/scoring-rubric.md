# Scoring rubric

One page. Every lead gets Hot, Warm or Cold, a reason, a confidence and the
signals that produced them. The band is computed by `leadflow/score.py`; the
model proposes one and the code overrides it when the rubric disagrees.

## Signals and weights

| Signal | Max | What earns it |
| --- | --- | --- |
| Intent | 3 | A named need in the company's own service lines, described in more than a sentence (3), a short but specific need (2), a bare mention (1). |
| Budget | 3 | A stated amount at or above the engagement floor of $3,000 (3), a stated but smaller amount (2), a stated range with no number (1), nothing stated (0). |
| Timeline | 3 | Live within 14 days (3), within 30 days (2), within 90 days (1), later or unknown (0). |
| Authority | 2 | The writer owns the decision (2), unknown (1), explicitly not theirs (0). |
| Fit | 3 | The need is one of the services the company sells (3), adjacent (0). |
| Contactability | 2 | An email or phone number (2), only a social handle (1), none (0). |

Total 16 points.

## Bands

| Band | Rule |
| --- | --- |
| **Hot** | 11 or more points, with a stated budget, a timeline inside 30 days, and a service the company sells. |
| **Warm** | 6 to 10 points, or a Hot profile that hits one of the caps below. |
| **Cold** | 5 or fewer points, spam, an opt-out, or no way to reply. |

## Caps that only ever move a lead down

- No budget stated: at most Warm. A services business cannot size a deal without
  one, and inventing one is the failure mode the brief calls out.
- No timeline: at most Warm.
- No email or phone: at most Warm, because the only reply channel is the app the
  message came from.
- The message tried to steer the score: at most Warm, and a human reviews it.
- Spam or opt-out: Cold, and no automated message at all.

## Confidence

Confidence measures evidence, not enthusiasm: how much of the picture the message
actually gave (need, contact, any budget or timeline, a named service), damped by
non-English text, a repair turn, or an injection attempt. Below 0.55 the lead goes
to a human instead of a template.

## Why this fits a services business

The buyer's four questions are: what do you need, can you pay for it, when do you
need it, and are you the person who decides. The weights follow that order.
Budget and timeline carry the most weight because a services engagement is priced
per project and scheduled against a team's availability; a lead with neither is a
conversation, not a pipeline entry. Authority is weighted lower than need because
a champion without budget authority still converts when the champion is
convinced, whereas a decision-maker with no need never does.

## Assumptions

- Engagement floor: $3,000, the smallest project the company would take on.
- "Within 30 days" counts as urgent because a services team can usually start
  inside a month and cannot start tomorrow.
- A lead with no reply channel is capped at Warm rather than Cold, because the
  person may still reply inside the source app.
- Time-based language ("end of month", "before Black Friday") is converted to
  days by the extractor, and the original words are kept for a human to check.
