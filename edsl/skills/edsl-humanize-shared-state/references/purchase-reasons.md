# Discover why customers buy and stop when new reasons slow down

Start a customer study with two candidate reasons. Customers can pick an existing reason or write in another. Later customers see the new wording, which lets the team collect repeated mentions and notice when the list stops growing.

```python
from edsl.examples.shared_state.live_status.purchase_reasons import build_survey

survey, states = build_survey(seed_reasons=["Lower price", "Better quality"], patience=10)
survey.save("purchase-reasons.ep")
```

A read supplies the current catalog plus **Other**. Selecting a listed reason records one observation. Selecting Other routes to free text; the observation counts when a valid suggestion arrives. A new label resets the streak of familiar reasons to zero. Leading and trailing whitespace and case differences collapse to the same reason. Semantically similar phrases can still create separate categories. The machine keys observations by respondent ID so replaying one accepted answer leaves the streak unchanged.

The `status` table counts customers by reason and shows the current streak. Write-in text becomes visible to later customers and can appear on the live page. The write-in prompt explains this before collection. For sensitive interviews, choose an alternative design with a reviewed list of labels.

Rehearse with `patience=2`. Have one customer write **Local service** and two others select it from the list. The table should show three customers for that reason and a streak of two. The next arrival stops at entry. This stopping rule measures novelty in the observed sequence; different recruitment orders can discover different reasons.
