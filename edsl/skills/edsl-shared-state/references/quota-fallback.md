# Balance assignments then switch arms when a quota is full

Balance initial assignments between East and West. East can accept one
completed review. When East fills, send any new East assignment to West.
Track West completions without checking a limit before entry. Stop people
who did not visit both clinics before assigning anything.

Keep the initial assignment and the final destination in different
questions. A reassignment still consumes the original reservation. If the
brief instead calls for balancing only among open clinics, use
[quota-filtered draws](quota-filtered-draws.md).

## Save the design

```python
from edsl import QuestionCompute, QuestionFreeText, QuestionMultipleChoice, Survey
from edsl.sharedstate import SharedState, SharedStateMap, balanced_allocator, completion_quota, current
from edsl.sharedstate.balanced_allocation import allocation_answer_template
from edsl.sharedstate.completion_quota import quota_answer_template

clinics = ["east", "west"]
scope = "clinic-routing"
initial = SharedStateMap(SharedState(initial=balanced_allocator(clinics))).by(scope).initial
quotas = {}
for name, limit in {"east": 1, "west": 100}.items():
    counter = SharedStateMap(SharedState(**{name: completion_quota(limit)}))
    quotas[name] = getattr(counter.by(scope), name)
person = current.agent.respondent_id
steps = [
    QuestionMultipleChoice(question_name="visited", question_text="Did you visit both clinics?",
                           question_options=["Yes", "No"]),
    initial.allocate(respondent_id=person), initial.read(),
    QuestionCompute(question_name="assigned", result_type="text",
                    question_text=allocation_answer_template("initial", 1)),
    quotas["east"].read(),
    QuestionCompute(question_name="capacity", result_type="text",
                    question_text=quota_answer_template("east", record=False)),
    QuestionCompute(question_name="destination", result_type="text",
                    question_text="{{ 'west' if capacity.answer == 'met' else assigned.answer }}"),
    QuestionFreeText(question_name="review", question_text="Review the {{ destination.answer }} clinic."),
]
for name in clinics:
    clinic = quotas[name]
    steps.extend([
        clinic.record(respondent_id=person), clinic.read(),
        QuestionCompute(question_name="count_" + name, result_type="text",
                        question_text=quota_answer_template(name, record=True)),
    ])
survey = Survey(steps)
survey.add_stop_rule("visited", "{{ visited.answer }} != 'Yes'")
survey.add_stop_rule("assigned", "{{ assigned.answer }} not in " + repr(clinics))
survey.add_stop_rule("capacity", "{{ capacity.answer }} not in ['open', 'met']")
for name in clinics:
    survey.add_skip_rule("count_" + name, "{{ destination.answer }} != " + repr(name))
survey.git.save("fallback.ep", sync_coop=False)
```

## Rehearse after reloading

Use a fresh local backend. Run one screen-out and four eligible arrivals
in sequence. Both pairs should get one initial assignment per clinic.
Exactly one person should switch clinics.

```python
from edsl import Agent, Model, Survey

saved = Survey.git.load("fallback.ep", sync_coop=False)
def answer(self, question, scenario):
    return self.traits["visit"] if question.question_name == "visited" else "Good"

initial, final = [], []
for i in range(5):
    person = Agent(traits={"respondent_id": str(i), "visit": "Yes" if i else "No"})
    person.add_direct_question_answering_method(answer)
    row = saved.by(person).by(Model("test")).run(
        cache=False, disable_remote_inference=True, disable_remote_cache=True,
        progress_bar=False, stop_on_exceptions=True,
    )[0].answer
    counted = {k for k in ("east", "west") if row.get("count_" + k) == "counted"}
    if not i:
        assert not row.get("assigned") and not counted
        continue
    initial.append(row["assigned"])
    final.append(row["destination"])
    assert counted == {final[-1]} and row["review"] == "Good"
assert initial.count("east") == 2 and final.count("east") == 1
assert sum(a != b for a, b in zip(initial, final)) == 1
```

Inspect `ep surveys show fallback.ep` for one balanced allocator and both
completion counters. The West threshold is only a reporting threshold.
Stable respondent IDs keep retries from incrementing a counter twice.
Concurrent arrivals can both observe East open before either finishes.
