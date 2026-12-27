# Balance assignments only among arms with open quotas

Two clinics can each accept one completed review. Read both completion
counters before picking a clinic. Balance assignments among the clinics
still open. If both are full, stop before reserving a place.

An assignment advances the allocator. Only a completed review advances the
clinic counter. If two people enter before either finishes, both may see
an open clinic. This design does not guarantee a hard cap under concurrency.

## Check an imported control group

Keep the control in the allocator even when it displays no questions. Inspect
the allocation report for omitted question lists.
Read the saved treatment field to select later pages. Test consent refusal,
each newly filled arm and an empty pool. The example below explicitly stops
on an empty pool. A QSF without that stop can continue to shared pages.

For a passive total keyed to a final completion code, verify that all earlier
exits exclude counting, including automatic quota stops. A completion can
then increment both the selected arm and the total. A respondent who reaches
the same completion code without an assignment increments only the total.

## Build and save

```python
from edsl import QuestionCompute, QuestionFreeText, Survey
from edsl.sharedstate import SharedState, SharedStateMap, balanced_allocator, completion_quota, current
from edsl.sharedstate.balanced_allocation import allocation_answer_template
from edsl.sharedstate.completion_quota import quota_answer_template

clinics = ["east", "west"]
scope = "clinic-reviews"
allocator = SharedStateMap(SharedState(
    clinic=balanced_allocator(clinics, with_eligibility=True),
)).by(scope).clinic
quotas = {}
for name, limit in {"east": 1, "west": 1}.items():
    counter = SharedStateMap(SharedState(**{name: completion_quota(limit)}))
    quotas[name] = getattr(counter.by(scope), name)
person = current.agent.respondent_id

def observe(key):
    return [quotas[key].read(),
            QuestionCompute(question_name=key, result_type="text",
                            question_text=quota_answer_template(key, record=False))]

def record(key):
    quota = quotas[key]
    return [quota.record(respondent_id=person), quota.read(),
            QuestionCompute(question_name="count_" + key, result_type="text",
                            question_text=quota_answer_template(key, record=True))]

pool = QuestionCompute(
    question_name="pool", result_type="json",
    question_text="""{{ ((['east'] if east.answer == 'open' else [])
                       + (['west'] if west.answer == 'open' else [])) | tojson }}""",
)
survey = Survey([
    *observe("east"), *observe("west"), pool,
    allocator.allocate(respondent_id=person, eligible=pool.answer),
    allocator.read(),
    QuestionCompute(question_name="assigned", result_type="text",
                    question_text=allocation_answer_template("clinic", 1)),
    QuestionFreeText(question_name="review", question_text="Review the {{ assigned.answer }} clinic."),
    *record("east"), *record("west"),
])
for key in clinics:
    survey.add_stop_rule(key, "{{ " + key + ".answer }} not in ['open', 'met']")
    survey.add_skip_rule("count_" + key, "{{ assigned.answer }} != " + repr(key))
survey.add_stop_rule("pool", "{{ pool.answer }} == []")
survey.add_stop_rule("assigned", "{{ assigned.answer }} not in {{ pool.answer }}")
survey.git.save("clinics.ep", sync_coop=False)
```

## Rehearse three arrivals

Use a fresh local backend and keep the same state across interviews.
Inspect `ep surveys show clinics.ep` for two completion quotas and a
balanced allocation with `eligible_question` set to `pool`.

```python
from edsl import Agent, Model, Survey

saved = Survey.git.load("clinics.ep", sync_coop=False)
def answer(self, question, scenario):
    return "Good"

remaining = {"east", "west"}
for rid in ("one", "two", "three"):
    person = Agent(traits={"respondent_id": rid})
    person.add_direct_question_answering_method(answer)
    row = saved.by(person).by(Model("test")).run(
        cache=False, disable_remote_inference=True, disable_remote_cache=True,
        progress_bar=False, stop_on_exceptions=True,
    )[0].answer
    assert set(row["pool"]) == remaining
    counted = {k for k in ("east", "west") if row.get("count_" + k) == "counted"}
    if remaining:
        assert counted == {row["assigned"]} and row["review"] == "Good"
        remaining.remove(row["assigned"])
    else:
        assert not counted and not row.get("assigned") and not row.get("review")
```

For a live study, use stable respondent IDs and a persistent backend.
Check whether each early exit should count. A Qualtrics automatic stop
can require a fresh check after the assignment as well as the initial read.
