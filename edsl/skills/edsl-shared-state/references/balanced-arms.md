# Assign treatments evenly across respondents

Only shoppers who visited today get an offer. Split the visitors evenly
between a discount and free delivery. Everyone can leave a comment.

Use one allocator for the study. Screen before making a reservation, then
read the saved assignment for each offer. To include everyone, remove the
visit question and its skip rule. For [independent counts per store](stratified-randomizers.md),
give each store its own allocator. For equal odds without balancing counts (`ep skills show edsl-surveys --reference references/screened-draws.md`),
use a uniform draw.

## Build and save

Run in a fresh directory. The allocator reserves one offer per respondent ID.
Guard the offer pages against a missing assignment as well as the other offer.

```python
from edsl import QuestionCompute, QuestionFreeText, QuestionMultipleChoice, Survey
from edsl.sharedstate import SharedState, SharedStateMap, balanced_allocator, current
from edsl.sharedstate.balanced_allocation import allocation_answer_template

offers = ["discount", "delivery"]
state = SharedState(offer=balanced_allocator(offers))
draw = SharedStateMap(state).by("shopper-study").offer
survey = Survey([
    QuestionMultipleChoice(question_name="visited", question_text="Did you visit today?",
                           question_options=["Yes", "No"]),
    draw.allocate(respondent_id=current.agent.respondent_id),
    draw.read(),
    QuestionCompute(question_name="assigned", result_type="text",
                    question_text=allocation_answer_template("offer", 1)),
    QuestionFreeText(question_name="discount", question_text="Would you use a 10% discount?"),
    QuestionFreeText(question_name="delivery", question_text="Would you use free delivery?"),
    QuestionFreeText(question_name="comment", question_text="Any comments?"),
])
survey.add_skip_rule("assigned", "{{ visited.answer }} != 'Yes'")
survey.add_stop_rule("assigned", "{{ assigned.answer }} not in " + repr(offers))
for offer in offers:
    survey.add_skip_rule(offer, "{{ assigned.answer if assigned else None }} != " + repr(offer))
survey.git.save("offers.ep", sync_coop=False)
```

Run `ep surveys show offers.ep`. Check for one entry in
`data.balanced_allocations` with a sample size of one. In `data.rules`,
verify that the visit rule runs before the allocation.

## Rehearse the saved survey

Use a fresh local backend. Six visitors should receive three offers of each
kind. Three nonvisitors should reach the comment without a reservation.

```python
from collections import Counter
from edsl import Agent, AgentList, Model, Survey

def answer(self, question, scenario):
    return self.traits["visit"] if question.question_name == "visited" else "ok"

people = AgentList()
for i, visit in enumerate(["No", "Yes", "Yes"] * 3):
    person = Agent(traits={"respondent_id": str(i), "visit": visit})
    person.add_direct_question_answering_method(answer)
    people.append(person)

saved = Survey.git.load("offers.ep", sync_coop=False)
results = saved.by(people).by(Model("test")).run(
    cache=False, disable_remote_inference=True, disable_remote_cache=True,
    progress_bar=False, stop_on_exceptions=True,
)
assert len(results) == len(people)
counts = Counter()
for row in results:
    a = row.answer
    shown = [k for k in ("discount", "delivery") if a.get(k) == "ok"]
    if row.agent.traits["visit"] == "Yes":
        assert shown == [a["assigned"]]
        counts.update(shown)
    else:
        assert not shown and a.get("assigned") is None
    assert a["comment"] == "ok"
assert counts == Counter(discount=3, delivery=3)
writes = [e for b in results.shared_state["bindings"]
          for e in b["events"] if e["kind"] == "write"]
assert len(writes) == 6 and all(e["target"] == "offer" for e in writes)
```

Use a study-specific scope, persistent state and stable respondent IDs in
the field. Counts advance when an offer is reserved. Compare those counts
with actual exposure and completed interviews separately.
