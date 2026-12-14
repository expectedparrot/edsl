# Shuffle questions in fixed page slots

Ask for a service rating twice and a price rating once. Shuffle these three
prompts on one page. Keep a comment box in the second position. Each rating
must have its own answer, including the two with identical wording.

In an empty directory, run the following commands.

```sh
ep surveys create --question-type free_text --question-name service_a --question-text "Rate the service." --output visits.ep
ep surveys add-question visits.ep --question-type free_text --question-name note --question-text "Any comments?"
ep surveys add-question visits.ep --question-type free_text --question-name price --question-text "Rate the price."
ep surveys add-question visits.ep --question-type free_text --question-name service_b --question-text "Rate the service."
ep surveys add-question-group visits.ep --name ratings --start service_a --end service_b
ep surveys add-question-order-block visits.ep --name prompts --question service_a --question price --question service_b --fixed-page-slots
ep surveys show visits.ep
```

Check `data.question_order.blocks`. The prompts block should contain exactly
three names in authored order, with `fixed_page_slots` set to true. The
comment box belongs to the page group but stays outside the pool.

Reopen the package and verify all six possible permutations by answer name.

```python
from itertools import permutations
from edsl import Survey

survey = Survey.git.load("visits.ep", sync_coop=False)
seen = set()
for seed in range(100):
    order = survey.draw_question_plan(order_seed=seed)["order"]
    page = survey.next_group(order=order)
    seen.add(tuple(page["question_names"]))
expected = {(a, "note", b, c) for a, b, c in permutations(["service_a", "price", "service_b"])}
assert seen == expected
```

For a full-page shuffle include every name in the pool. Never use the same
answer name twice. If a follow-up needs a particular response, put it after
the page and reference its unique name. Check exposure order in Results
to distinguish the first rating shown from the rating named service_a.
