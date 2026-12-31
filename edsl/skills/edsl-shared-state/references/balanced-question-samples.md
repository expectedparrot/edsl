# Balance two of five questions and shuffle their order

Each visitor rates two services. Keep the welcome and closing prompts fixed.
Spread exposure evenly across services as people reach the page.

Reserve two distinct IDs per respondent. Shuffle all five prompts with
`randomize_question_order` and skip each unreserved prompt. Filtering this
permutation preserves a random order for the two shown. A second sample
could drop a reserved question. Keep the IDs free of the pipe character.

The trip and services sections also change places. Keep the reservation,
welcome, bank and closing prompt together in one block. Everyone visits
both sections. Omit the block order if sections should stay fixed.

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
    QuestionFreeText(question_name="travel", question_text="How far did you travel?"),
])
survey.add_stop_rule("pick", "not {{ pick.answer }}")
for name in bank:
    survey.add_skip_rule(name, f"'|{name}|' not in " + "{{ pick.answer }}")
survey.add_question_group("pick", "pick", "reservation")
survey.add_question_group("welcome", "closing", "feedback")
survey.randomize_question_order("service_order", bank)
survey.add_question_group("travel", "travel", "journey")
survey.randomize_block_order("sections", {
    "services": ["pick", "welcome", *bank, "closing"],
    "trip": ["travel"],
})
survey.git.save("bank.ep", sync_coop=False)

saved = Survey.git.load("bank.ep", sync_coop=False)
seen, positions = set(), set()
for seed in range(16):
    order = saved.draw_question_plan(order_seed=seed)["order"]
    start = order.index("pick")
    positions.add(start)
    assert order[start + 1] == "welcome" and order[start + 7] == "closing"
    assert set(order[start + 2:start + 7]) == set(bank)
    page = saved.next_group("reservation", {"pick": "|parking|cleaning|"}, order=order)
    seen.add(tuple(page["question_names"]))
assert positions == {0, 1}
assert seen == {
    ("welcome", "parking", "cleaning", "closing"),
    ("welcome", "cleaning", "parking", "closing"),
}
```

## Check balance across people

Run this in the same directory. Use five distinct IDs, then repeat
each ID. The saved survey should return the same pair on a retry.
Compare each reservation with the prompts actually answered.

```python
from collections import Counter
from edsl import Agent, AgentList, Model, Survey

saved = Survey.git.load("bank.ep", sync_coop=False)
ids = [str(i) for i in range(5)]
people = AgentList([Agent(traits={"respondent_id": rid}) for rid in ids + ids])
results = saved.by(people).by(Model("test", canned_response="ok")).run(
    cache=False, disable_remote_inference=True, disable_remote_cache=True,
    progress_bar=False, stop_on_exceptions=True,
)
visits = {}
for row in results:
    pair = set(row.answer["pick"].strip("|").split("|"))
    answered = {name for name in ("checkin", "parking", "shuttle", "cleaning", "checkout")
                if row.answer.get(name) == "ok"}
    assert len(pair) == 2 and pair == answered
    assert row.answer["travel"] == "ok"
    assert visits.setdefault(row.agent.traits["respondent_id"], pair) == pair
counts = Counter(item for pair in visits.values() for item in pair)
assert len(results) == 10 and len(counts) == 5 and set(counts.values()) == {2}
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
