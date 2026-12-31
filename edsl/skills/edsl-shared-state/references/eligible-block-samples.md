# Balance up to two eligible blocks per respondent

Ask commuters which routes they know. Show at most two of those routes in
random order. For each one, ask about comfort and then reliability.
Ask everyone a closing question.

Use one allocator across commuters. Reserve only among eligible routes.
When only one qualifies, reserve it once. When none qualify, skip the
reservation. Shuffle whole blocks separately so the two questions about
each route stay together. Do not sample again when shuffling.

## Build and save

Use stable IDs without `|`. The assignment uses delimiters so that a route
called `red` cannot match `red_express`.

```python
from edsl import QuestionCompute, QuestionFreeText, QuestionMultipleChoice, Survey
from edsl.sharedstate import SharedState, SharedStateMap, balanced_allocator, current
from edsl.sharedstate.balanced_allocation import allocation_answer_template

routes = ["red", "red_express", "blue"]
screen = QuestionMultipleChoice(
    question_name="known", question_text="Which routes do you know?",
    question_options=["All three", "Both red routes", "Blue only", "None"],
)
pool = QuestionCompute(
    question_name="pool", result_type="json",
    question_text="""{{ {'All three': ['red', 'red_express', 'blue'],
                       'Both red routes': ['red', 'red_express'],
                       'Blue only': ['blue'], 'None': []}[known.answer] | tojson }}""",
)
machine = balanced_allocator(routes, sample_size=2, with_eligibility=True, allow_shortfall=True)
draw = SharedStateMap(SharedState(routes=machine)).by("commuters").routes
steps = [
    screen, pool,
    draw.allocate(respondent_id=current.agent.respondent_id, eligible=pool.answer),
    draw.read(),
    QuestionCompute(question_name="assigned", result_type="text",
                    question_text=allocation_answer_template("routes", 2, eligible_question="pool")),
]
blocks = {}
for route in routes:
    blocks[route] = []
    for topic in ["comfort", "reliability"]:
        name = route + "_" + topic
        blocks[route].append(name)
        steps.append(QuestionFreeText(question_name=name,
            question_text=f"How was {topic} on the {route.replace('_', ' ')} route?"))
steps.append(QuestionFreeText(question_name="finish", question_text="Any other comments?"))
survey = Survey(steps)
survey.randomize_block_order("route_order", blocks)
survey.add_skip_rule("assigned", "{{ pool.answer }} == []")
survey.add_stop_rule("assigned", "not {{ assigned.answer }}")
for route, names in blocks.items():
    for name in names:
        survey.add_skip_rule(name, repr("|" + route + "|") +
                             " not in ({{ assigned.answer if assigned else None }} or '')")
survey.git.save("routes.ep", sync_coop=False)
```

Inspect `ep surveys show routes.ep`. In `data.balanced_allocations`, check
that `eligible_question` is `pool`, `sample_size` is 2 and `allow_shortfall`
is true. Check the three blocks in `data.question_order`.

## Rehearse the saved survey

Use a fresh backend. Check zero, one, two and three eligible routes.
Compare the questions answered with the saved assignment in each interview.

```python
from edsl import Agent, Model, Survey

saved = Survey.git.load("routes.ep", sync_coop=False)
def answer(self, question, scenario):
    return self.traits["known_routes"] if question.question_name == "known" else "ok"

cases = {"None": [], "Blue only": ["blue"], "Both red routes": ["red", "red_express"],
         "All three": ["red", "red_express", "blue"]}
for i, (label, expected) in enumerate(cases.items()):
    person = Agent(traits={"respondent_id": str(i), "known_routes": label})
    person.add_direct_question_answering_method(answer)
    row = saved.by(person).by(Model("test")).run(
        cache=False, disable_remote_inference=True, disable_remote_cache=True,
        progress_bar=False, stop_on_exceptions=True,
    )[0].answer
    assert row["pool"] == expected and row["finish"] == "ok"
    value = row.get("assigned")
    selected = value.strip("|").split("|") if value else []
    assert len(set(selected)) == len(selected) == min(2, len(expected))
    assert set(selected) <= set(expected)
    for route in cases["All three"]:
        for topic in ["comfort", "reliability"]:
            assert (row.get(route + "_" + topic) == "ok") == (route in selected)
```

Keep the same backend and stable respondent IDs when resuming interviews.
A retry keeps its original reservation. Counts track reservations, so a
commuter who leaves early can count even if they never saw a route.
Leave out `allow_shortfall` when every assignment must have exactly two routes.
