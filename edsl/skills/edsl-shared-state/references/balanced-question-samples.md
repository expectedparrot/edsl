# Balance two of five questions and shuffle their order

Each visitor rates two services. Keep the welcome and closing prompts fixed.
Spread exposure evenly across services as people reach the page.

Reserve two distinct IDs per respondent. Shuffle all five prompts with
`randomize_question_order` and skip each unreserved prompt. Filtering this
permutation preserves a random order for the two shown. A second sample
could drop a reserved question. Keep the IDs free of the pipe character.

```python
from edsl import QuestionCompute, QuestionFreeText, Survey
from edsl.sharedstate import SharedState, SharedStateMap, balanced_allocator, current
from edsl.sharedstate.balanced_allocation import allocation_answer_template

bank = ["checkin", "parking", "shuttle", "cleaning", "checkout"]
states = SharedStateMap(SharedState(services=balanced_allocator(bank, sample_size=2)))
ledger = states.by("hotel-feedback").services
survey = Survey([
    ledger.allocate(respondent_id=current.agent.respondent_id),
    ledger.read(),
    QuestionCompute(question_name="pick", result_type="text",
                    question_text=allocation_answer_template("services", 2)),
    QuestionFreeText(question_name="welcome", question_text="What brought you here?"),
    *[QuestionFreeText(question_name=name, question_text=f"How was {name}?")
      for name in bank],
    QuestionFreeText(question_name="closing", question_text="What could we improve?"),
])
survey.add_stop_rule("pick", "not {{ pick.answer }}")
for name in bank:
    survey.add_skip_rule(name, f"'|{name}|' not in " + "{{ pick.answer }}")
survey.add_question_group("pick", "pick", "reservation")
survey.add_question_group("welcome", "closing", "feedback")
survey.randomize_question_order("service_order", bank)
survey.git.save("bank.ep", sync_coop=False)

saved = Survey.git.load("bank.ep", sync_coop=False)
seen = set()
for seed in range(16):
    order = saved.draw_question_plan(order_seed=seed)["order"]
    page = saved.next_group("reservation", {"pick": "|parking|cleaning|"}, order=order)
    seen.add(tuple(page["question_names"]))
assert seen == {
    ("welcome", "parking", "cleaning", "closing"),
    ("welcome", "cleaning", "parking", "closing"),
}
```

Inspect the membership count and the larger permutation together.

```sh
ep surveys show bank.ep
```

Check that `data.balanced_allocations` has a sample size of two and
`data.question_order.blocks` lists five services. The test above supplies
an example reservation. For a live run use a shared backend, a stable
scope and a stable respondent ID. Count reservations when people reach
the bank. An interruption after that point still consumes the reservation.
Reuse the saved survey to resume. Rebuilding creates a new allocator.
