# Shuffle rating rows and repeat the same order on follow-up pages

Ask about the cost of two travel modes and then their comfort. Half of
the interviews should see the bus first on both pages in expectation.
The other half should see the train first on both. Use group presentation
for a human survey.

Run these commands in an empty directory.

```sh
ep surveys create --question-type free_text --question-name cost_bus --question-text "Rate bus cost." --output travel.ep
ep surveys add-question travel.ep --question-type free_text --question-name cost_train --question-text "Rate train cost."
ep surveys add-question travel.ep --question-type free_text --question-name comfort_bus --question-text "Rate bus comfort."
ep surveys add-question travel.ep --question-type free_text --question-name comfort_train --question-text "Rate train comfort."
ep surveys add-question-group travel.ep --name costs --start cost_bus --end cost_train
ep surveys add-question-group travel.ep --name comfort --start comfort_bus --end comfort_train
ep surveys add-question-order-block travel.ep --name first --question cost_bus --question cost_train --fixed-page-slots
ep surveys add-question-order-block travel.ep --name second --question comfort_bus --question comfort_train --fixed-page-slots --follow-order-of first
ep surveys show travel.ep
```

Inspect `data.question_order.blocks`. The second block follows `first`.
Each list uses bus then train in its declared positions. The prompts
and answers have distinct names. A fixed comment may sit between the
ratings if you leave it outside the shuffle.

```python
from edsl import Survey

survey = Survey.load("travel.ep")
seen = set()
for seed in range(20):
    order = survey.draw_question_plan(order_seed=seed)["order"]
    modes = [name.split("_")[1] for name in order]
    assert modes[:2] == modes[2:]
    seen.add(modes[0])
assert seen == {"bus", "train"}
```

For sampled sliders, use one saved draw of IDs and skip unselected IDs
on both pages. Keep all slots in the two blocks. Membership is determined
by the draw even when a visible answer is blank. A third follow-up can
also point to `first`. The [migration guide](qualtrics-migration.md)
explains how to inspect imported samples.
