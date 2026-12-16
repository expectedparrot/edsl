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

## Sample one prompt and shuffle the rest

Sample one prompt between two shuffled ratings.

Keep a single middle position for delivery or support. Shuffle price and
quality around it. Use one saved draw for both skip rules, so exactly one
middle question appears. Choose this version when each person should have
equal odds of seeing either prompt and the totals may differ.

```python
from edsl import QuestionFreeText, QuestionRandom, Survey

survey = Survey([
    QuestionRandom(question_name="draw"),
    *[QuestionFreeText(question_name=n, question_text=f"How was the {n}?")
      for n in ["price", "delivery", "support", "quality"]],
])
survey.add_skip_rule("delivery", "{{ draw.answer }} >= 0.5")
survey.add_skip_rule("support", "{{ draw.answer }} < 0.5")
survey.add_question_group("draw", "draw", "selection")
survey.add_question_group("price", "quality", "ratings")
survey.randomize_question_order("ratings_order", ["price", "quality"], fixed_page_slots=True)
survey.git.save("uniform.ep", sync_coop=False)

saved = Survey.git.load("uniform.ep", sync_coop=False)
for value, expected in [(0.0, "delivery"), (0.49, "delivery"), (0.5, "support"), (0.99, "support")]:
    seen = set()
    for seed in range(32):
        order = saved.draw_question_plan(order_seed=seed)["order"]
        page = saved.next_group("selection", {"draw": value}, order=order)
        seen.add(tuple(page["question_names"]))
    assert seen == {("price", expected, "quality"), ("quality", expected, "price")}
```

## Balance the sampled prompt across people

Ask about price and quality in either order. Between them ask about
delivery or support, balancing exposure across people. Place both
alternatives in the middle and let one reservation choose the visible
one. Only the ratings belong to the shuffle.

```python
from edsl import QuestionCompute, QuestionFreeText, Survey
from edsl.sharedstate import SharedState, SharedStateMap, balanced_allocator, current
from edsl.sharedstate.balanced_allocation import allocation_answer_template

options = ["delivery", "support"]
states = SharedStateMap(SharedState(service=balanced_allocator(options)))
ledger = states.by("service-feedback").service
survey = Survey([
    ledger.allocate(respondent_id=current.agent.respondent_id),
    ledger.read(),
    QuestionCompute(question_name="pick", result_type="text",
                    question_text=allocation_answer_template("service", 1)),
    *[QuestionFreeText(question_name=n, question_text=f"How was the {n}?")
      for n in ["price", *options, "quality"]],
])
survey.add_stop_rule("pick", "{{ pick.answer }} not in ['delivery', 'support']")
for name in options:
    survey.add_skip_rule(name, "{{ pick.answer }} != " + repr(name))
survey.add_question_group("pick", "pick", "allocation")
survey.add_question_group("price", "quality", "ratings")
survey.randomize_question_order("ratings_order", ["price", "quality"], fixed_page_slots=True)
survey.git.save("service.ep", sync_coop=False)

saved = Survey.git.load("service.ep", sync_coop=False)
seen = set()
for seed in range(32):
    order = saved.draw_question_plan(order_seed=seed)["order"]
    for name in options:
        page = saved.next_group("allocation", {"pick": name}, order=order)
        seen.add(tuple(page["question_names"]))
assert seen == {(a, name, b) for name in options
                for a, b in [("price", "quality"), ("quality", "price")]}
```

This path check supplies each allocation outcome directly. For live runs
use one stable `agent.respondent_id` per person and keep the saved survey
and shared-state backend. Run `ep surveys show service.ep` and check
`data.balanced_allocations` and `data.question_order.blocks` separately.

## Split a balanced sample around a fixed check

Reserve four of five service ratings. Show two on the first page and
two on the second page with an attention check between them. A run is
an uninterrupted set of slots on one page. Each run uses a separate
slice of the same reservation. Keep all candidates in each run. Match
IDs against the slice to decide which copies appear.

```python
from edsl import QuestionCompute, QuestionFreeText, Survey
from edsl.sharedstate import SharedState, SharedStateMap, balanced_allocator, current
from edsl.sharedstate.balanced_allocation import allocation_answer_template

bank = ["delivery", "support", "price", "returns", "quality"]
state = SharedStateMap(SharedState(ratings=balanced_allocator(bank, sample_size=4)))
book = state.by("service-study").ratings
items = [
    book.allocate(respondent_id=current.agent.respondent_id),
    book.read(),
    QuestionCompute(question_name="pick", result_type="text",
                    question_text=allocation_answer_template("ratings", 4)),
]
groups, rules = [], []
for i, (start, stop) in enumerate([(1, 3), (3, 4), (4, 5)]):
    if i == 2:
        items.append(QuestionFreeText(question_name="check", question_text="Please enter OK."))
    names = []
    for key in bank:
        name = f"rating_{i}_{key}"
        names.append(name)
        items.append(QuestionFreeText(question_name=name, question_text=f"How was {key}?"))
        # The leading pipe creates an empty element at index zero.
        test = '{{ "' + key + '" in pick.answer.split("|")[' + str(start) + ':' + str(stop) + '] }}'
        rules.append((name, "'" + test + "' != 'True'"))
    groups.append(names)
survey = Survey(items)
survey.add_stop_rule("pick", "not {{ pick.answer }} or {{ pick.answer }}[:1] != '|'")
survey.add_question_group("pick", "pick", "reservation")
survey.add_question_group(groups[0][0], groups[0][-1], "first")
survey.add_question_group(groups[1][0], groups[2][-1], "second")
for name, rule in rules:
    survey.add_skip_rule(name, rule)
for i, names in enumerate(groups):
    survey.randomize_question_order(f"run_{i}", names, fixed_page_slots=True)
order = survey.draw_question_plan(order_seed=4)["order"]
answers = {"pick": "|delivery|quality|returns|price|"}
one = survey.next_group("reservation", answers, order=order)
assert set(one["question_names"]) == {"rating_0_delivery", "rating_0_quality"}
answers.update(dict.fromkeys(one["question_names"], "good"))
two = survey.next_group("first", answers, order=order)
assert two["question_names"] == ["rating_1_returns", "check", "rating_2_price"]
```

For a QSF import, find `balanced_slot_sample` in `data.allocations`.
Its offsets start at zero in the list of nonempty IDs. Check each run's
`members` by source ID and compare the visible names on resume. Keep
the same respondent ID and state backend throughout the interview.
