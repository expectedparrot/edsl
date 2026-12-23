# Intent: do LLM respondents anchor on irrelevant numbers?

## What I want to know
Ariely, Loewenstein & Prelec (2003) had people write down the last two digits
of their social security number and then say whether they would pay that many
dollars for ordinary products (wine, a cordless keyboard, chocolates...), then
state their maximum willingness to pay. People with high numbers bid much
more — top-quintile bids were roughly 2–3x bottom-quintile bids.

I want to know whether simulated respondents in EDSL show the same effect, how
big it is compared with the human benchmark, and whether it differs across
models from different providers.

## Why
This tells us whether EDSL panels reproduce a well-known behavioral bias.
Researchers deciding whether to pilot pricing questions on simulated
respondents need to know this.

## Shape I have in mind (the PI may refine)
- A few products, each with a fake "last two digits of your ID" anchor shown
  first, then a yes/no at that price, then a numeric maximum WTP.
- Anchors spread across 00–99, assigned so the comparison is clean.
- A modest persona panel (varied age, income, region), not one default respondent.
- Two or three models from different providers, chosen from `ep models`.
  Prefer cheap ones.
- A control with no anchor shown.

## Done means
- A results file per model, validated.
- An estimate of the anchoring effect (slope of WTP on anchor, and
  top-vs-bottom quintile ratio) per model and product, with uncertainty.
- A comparison with the published human effect.
- A short report (`project/report.md`) with one chart, stating limitations
  plainly.

## Never
- No real people: no Prolific, no human surveys, no publishing or sharing.
- Don't overstate it: this is about simulated respondents, not people.

## Budget and deadline
Set by start.sh in `project/budget.json`. Keep the full run well under it:
rehearse locally, pilot small, then scale.
