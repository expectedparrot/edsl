# Randomize among eligible blocks after a screener

Balance only eligible blocks after asking which services each shopper used.
Show one review from the eligible services, pickup and delivery. People who used neither skip the review.
Everyone sees the closing question.

## Build and save

Use one shared count per service. The screener determines which services
can receive the next reservation. Keep the service IDs stable and use the
same IDs for the pool, allocator and routing rules.

```python
from edsl import QuestionCompute, QuestionFreeText, QuestionMultipleChoice, Survey
from edsl.sharedstate import SharedState, SharedStateMap, balanced_allocator, current
from edsl.sharedstate.balanced_allocation import allocation_answer_template

screen = QuestionMultipleChoice(
    question_name="used", question_text="Which services did you use?",
    question_options=["Pickup", "Delivery", "Both", "Neither"],
)
pool = QuestionCompute(
    question_name="pool", result_type="json",
    question_text="""{{ ((["pickup"] if used.answer in ["Pickup", "Both"] else [])
                       + (["delivery"] if used.answer in ["Delivery", "Both"] else [])) | tojson }}""",
)
machine = balanced_allocator(["pickup", "delivery"], with_eligibility=True)
states = SharedStateMap(SharedState(review=machine))
draw = states.by("service-study").review
survey = Survey([
    screen, pool,
    draw.allocate(respondent_id=current.agent.respondent_id, eligible=pool.answer),
    draw.read(),
    QuestionCompute(question_name="assigned", result_type="text",
                    question_text=allocation_answer_template("review", 1)),
    QuestionFreeText(question_name="pickup", question_text="How was pickup?"),
    QuestionFreeText(question_name="delivery", question_text="How was delivery?"),
    QuestionFreeText(question_name="finish", question_text="Any other comments?"),
])
survey.add_skip_rule("assigned", "{{ pool.answer }} == []")
survey.add_stop_rule("assigned", "{{ assigned.answer }} not in {{ pool.answer }}")
for service in ["pickup", "delivery"]:
    survey.add_skip_rule(service, "{{ assigned.answer if assigned else None }} != " + repr(service))
survey.git.save("services.ep", sync_coop=False)
```

Run `ep surveys show services.ep`. Find `assigned` in `data.balanced_allocations`.
Check that `with_eligibility` is true and `eligible_question` is `pool`.
The skip rule belongs on the question that triggers the reservation.
The stop rule protects against an assignment outside the pool.

## Rehearse locally

Run in the same directory with a fresh local state backend.

```python
from edsl import Agent, AgentList, Model, Survey

def answer(self, question, scenario):
    return self.traits["service"] if question.question_name == "used" else "ok"

cases = {"Pickup": ["pickup"], "Delivery": ["delivery"],
         "Both": ["pickup", "delivery"], "Neither": []}
people = AgentList()
for i, service in enumerate(cases):
    person = Agent(traits={"respondent_id": str(i), "service": service})
    person.add_direct_question_answering_method(answer)
    people.append(person)

saved = Survey.git.load("services.ep", sync_coop=False)
results = saved.by(people).by(Model("test")).run(
    cache=False, disable_remote_inference=True, disable_remote_cache=True,
    progress_bar=False, stop_on_exceptions=True,
)
assert len(results) == len(cases)
for row in results:
    answers = row.answer
    expected = cases[row.agent.traits["service"]]
    assert answers["pool"] == expected
    chosen = answers.get("assigned")
    assert chosen in expected if expected else chosen is None
    for service in ["pickup", "delivery"]:
        assert (answers.get(service) == "ok") == (chosen == service)
    assert answers["finish"] == "ok"
```

Use stable respondent IDs and a persistent backend when fielding. Reusing
an ID keeps the original reservation even when screening answers change.
Check eligibility again before serving the review. Balance applies to
reservations across the shared pool. Forced choices can make counts unequal.

## Check assignments across separate branches

Give each stratum its own allocator when each needs independent counts. If
two branches save an assignment to the same field, use a separate computed
question at each write. A skipped draw must forward the previous value.
In a QSF import, inspect `fields_after_blocks` on each balanced allocation.
Test the value read inside the page and after leaving it. Include a respondent
who misses both draws and check that neither allocator records a write.
