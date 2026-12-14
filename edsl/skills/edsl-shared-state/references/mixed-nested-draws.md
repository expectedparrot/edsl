# Balance the outer draw and take a uniform sample inside one section

Give every shopper two of three topics. Keep topic counts balanced across
shoppers. When products appears, ask about two of three drinks chosen
uniformly without replacement. Everyone gets a final comment box.

Check what “randomly” means in the brief. This recipe assumes an equal chance
for each item on each visit. For even exposure across people at both levels,
use [two balanced draws](balanced-randomizers.md). To shuffle every item
within a topic, omit the inner `sample_size`.

Decide who selects each sample before building the survey. Shared state
reserves topics. The outer block order shuffles all three candidates and
skip rules hide the unassigned one. Sampling again at that level could
drop an assigned topic. Only the inner order needs `sample_size`.
Guard every drink with the same products rule so the whole section
disappears together.

## Build and save

Run in a fresh directory. The topic IDs must be distinct and contain no
`|` because the allocation template uses that delimiter for membership.

```python
from edsl import QuestionCompute, QuestionFreeText, Survey
from edsl.sharedstate import SharedState, SharedStateMap, balanced_allocator, current
from edsl.sharedstate.balanced_allocation import allocation_answer_template

pool = balanced_allocator(["products", "service", "price"], sample_size=2)
draw = SharedStateMap(SharedState(topics=pool)).by("feedback").topics
drinks = ["tea", "coffee", "juice"]
survey = Survey([
    draw.allocate(respondent_id=current.agent.respondent_id),
    draw.read(),
    QuestionCompute(question_name="topics", result_type="text",
                    question_text=allocation_answer_template("topics", 2)),
    *[QuestionFreeText(question_name=name, question_text=f"How was the {name}?")
      for name in [*drinks, "service", "price"]],
    QuestionFreeText(question_name="finish", question_text="Any comments?"),
])
survey.add_stop_rule("topics", "not {{ topics.answer }}")
sections = {"products": drinks, "service": ["service"], "price": ["price"]}
for topic, names in sections.items():
    for name in names:
        survey.add_skip_rule(name, f"'|{topic}|' not in " + "({{ topics.answer }} or '')")

survey.randomize_block_order("sections", sections)
survey.randomize_block_order("items", {d: [d] for d in drinks}, sample_size=2)
survey.git.save("mixed.ep", sync_coop=False)
```

Run `ep surveys show mixed.ep`. Check for one entry in
`data.balanced_allocations` with question `topics`. In
`data.question_order.block_order`, only `items` samples two blocks.
Check that `data.block_order_parents.items.parent_block` is `products`.
Inspect `data.rules` for all three drinks.

## Rehearse with scripted answers

The plan shows the potential drink pair before skip rules run. Check
actual responses separately. Start with fresh local counts and use a
stable respondent ID per shopper.

```python
from collections import Counter
from edsl import Agent, AgentList, Model, Survey

saved = Survey.git.load("mixed.ep", sync_coop=False)
drinks = {"tea", "coffee", "juice"}
pairs = {frozenset(saved.draw_question_plan(sampling_seed=i, order_seed=i)["order"]) & drinks
         for i in range(40)}
assert pairs == {frozenset(drinks - {d}) for d in drinks}

def answer(self, question, scenario):
    return "ok"

people = AgentList()
for i in range(9):
    person = Agent(traits={"respondent_id": str(i)})
    person.add_direct_question_answering_method(answer)
    people.append(person)
results = saved.by(people).by(Model("test")).run(
    cache=False, disable_remote_inference=True, disable_remote_cache=True,
    progress_bar=False, stop_on_exceptions=True,
)
counts = Counter()
for row in results:
    answers = row.answer
    topics = set(answers["topics"].strip("|").split("|"))
    assert len(topics) == 2 and answers["finish"] == "ok"
    shown = {name for name in drinks if answers.get(name) == "ok"}
    assert len(shown) == (2 if "products" in topics else 0)
    for name in ["service", "price"]:
        assert (answers.get(name) == "ok") == (name in topics)
    counts.update(topics)
assert counts == Counter(products=6, service=6, price=6)
```

Nine shoppers reserve 18 topic slots. Six shoppers reach products and
give 12 drink ratings. The counts for individual drinks can vary. If
those counts also need to balance, use a second reservation on entry to
products as in [two balanced draws](balanced-randomizers.md). In a live
study, keep the shared state and IDs across retries. Compare reservations
with completed answers to measure drop-off.
