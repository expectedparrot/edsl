# Balance topics and shuffle all questions within each topic

Give each shopper two of three topics. Balance topic assignments across
shoppers. Shuffle the two topics and ask both questions in each selected
topic in random order. Finish with a comment box.

Use one shared allocator for topic selection. Apply the same skip rule
to both questions in a topic so they stay together. Leave `sample_size`
off every block order. The allocator already chose the topics, and each
shopper should see all the questions in the topics they get.

## Assign one of two arms and shuffle its pages

For a two-arm experiment, use the two arm IDs as section keys. Set
`sample_size=1` on the allocator and pass `1` to
`allocation_answer_template`. A single assignment returns a plain ID.
Use `survey.add_skip_rule(q, "{{ topics.answer }} != " + repr(topic))`
for every question in that arm. Retain both inner shuffles. Check that
only the assigned arm has answers and that both page orders occur.

## Build and save

Run in a fresh directory. Use short topic IDs without `|` because that
character separates the reserved IDs in the answer.

```python
from edsl import QuestionCompute, QuestionFreeText, Survey
from edsl.sharedstate import SharedState, SharedStateMap, balanced_allocator, current
from edsl.sharedstate.balanced_allocation import allocation_answer_template

sections = {"food": ["soup", "salad"], "drinks": ["tea", "coffee"],
            "service": ["greeting", "checkout"]}
pool = balanced_allocator(list(sections), sample_size=2)
draw = SharedStateMap(SharedState(topics=pool)).by("shop").topics
survey = Survey([
    draw.allocate(respondent_id=current.agent.respondent_id),
    draw.read(),
    QuestionCompute(question_name="topics", result_type="text",
                    question_text=allocation_answer_template("topics", 2)),
    *[QuestionFreeText(question_name=q, question_text=f"How was the {q}?")
      for pair in sections.values() for q in pair],
    QuestionFreeText(question_name="finish", question_text="Any comments?"),
])
survey.add_stop_rule("topics", "not {{ topics.answer }}")
survey.randomize_block_order("sections", sections)
for topic, pair in sections.items():
    for q in pair:
        survey.add_skip_rule(q, f"'|{topic}|' not in " + "({{ topics.answer }} or '')")
    survey.randomize_block_order(topic + "_order", {q: [q] for q in pair})
survey.git.save("shop.ep", sync_coop=False)
```

Run `ep surveys show shop.ep`. Check for a single reservation in
`data.balanced_allocations`, four orders in `data.question_order.block_order`
and three children in `data.block_order_parents`.

## Check ordering and actual answers

Each plan includes all three topics before the skip rules run. Check the
pairs stay adjacent and both orders occur. Then check the answers from
nine scripted shoppers with fresh local counts.

```python
from collections import Counter
from edsl import Agent, AgentList, Model, Survey

saved = Survey.git.load("shop.ep", sync_coop=False)
sections = {"food": ["soup", "salad"], "drinks": ["tea", "coffee"],
            "service": ["greeting", "checkout"]}
plans = [saved.draw_question_plan(order_seed=i)["order"] for i in range(32)]
for a, b in sections.values():
    assert {plan.index(a) - plan.index(b) for plan in plans} == {-1, 1}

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
    topics = set(row.answer["topics"].strip("|").split("|"))
    assert len(topics) == 2 and row.answer["finish"] == "ok"
    for topic, pair in sections.items():
        for q in pair:
            assert (row.answer.get(q) == "ok") == (topic in topics)
    counts.update(topics)
assert counts == Counter(food=6, drinks=6, service=6)
```

Expect six assignments per topic and 36 item answers. The allocator balances
assignments. Dropout can change completed counts. In a live study, preserve
the backend and each shopper's ID across retries.

If the brief calls for a subset of items, decide whether each item should
have an [equal chance per visit](mixed-nested-draws.md) or
[balanced counts across visits](balanced-randomizers.md).
