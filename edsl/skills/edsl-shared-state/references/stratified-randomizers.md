# Stratified randomization from a brief

Balance assignments within groups by using a separate allocator for each group.

Balance offers independently within each store. Ask shoppers whether they
visited East or West. Show one offer to each shopper from those stores. Anyone
who visited neither skips both offers. Everyone sees the closing question.

Use independent reservation counts for the two stores. If people instead
share counts and differ only in which offers they can receive, use the
[eligible pool example](eligible-randomizers.md).

## Adapt this to demographic groups

For “evenly present one of three conditions within each demographic group,”
collect the group before reserving a condition. Start with two groups.
Replace East and West consistently in the question, the reservations,
the `assigned` expression and the rehearsal. Keep a “Neither” response
for people outside both groups. It skips both reservations.

To try three conditions in the store example, uncomment the pickup offer
and rerun both steps in a fresh directory. The rehearsal uses two shoppers
per offer in each store. Check that the
third condition appears twice in each store and that each shopper uses
only one reservation.

If the brief only asks for demographics after assignment, use
[one shared pool](balanced-arms.md) and keep that question downstream.

## Build the survey

Run this in a fresh directory. The skip rule on each computed draw
prevents a reservation in the other store. Read the store answer again when combining the draws. Testing the
truthiness of a skipped question can select a reference to the question
instead of an answer.

```python
from edsl import QuestionCompute, QuestionFreeText, QuestionMultipleChoice, Survey
from edsl.sharedstate import SharedState, SharedStateMap, balanced_allocator, current
from edsl.sharedstate.balanced_allocation import allocation_answer_template

prompts = {
    "delivery": "Would you use free delivery?",
    "discount": "Would you use a 10% discount?",
    # "pickup": "Would you use free pickup?",
}
offers = list(prompts)
stores = ["East", "West"]
screen = QuestionMultipleChoice(
    question_name="store", question_text="Which store did you visit?",
    question_options=stores + ["Neither"],
)

def reserve(store):
    machine = balanced_allocator(offers)
    draw = SharedStateMap(SharedState(offer=machine)).by("pilot-" + store).offer
    return [
        draw.allocate(respondent_id=current.agent.respondent_id),
        draw.read(),
        QuestionCompute(question_name=store.lower(), result_type="text",
                        question_text=allocation_answer_template("offer", 1)),
    ]

survey = Survey([
    screen, *reserve("East"), *reserve("West"),
    QuestionCompute(question_name="assigned", result_type="text",
                    question_text="""{{ west.answer if store.answer == 'West'
                        else (east.answer if store.answer == 'East' else 'none') }}"""),
    *[QuestionFreeText(question_name=name, question_text=text) for name, text in prompts.items()],
    QuestionFreeText(question_name="finish", question_text="Any comments?"),
])
for store in stores:
    name = store.lower()
    survey.add_skip_rule(name, "{{ store.answer }} != " + repr(store))
    survey.add_stop_rule(name, "{{ " + name + ".answer }} not in " + repr(offers))
for offer in offers:
    survey.add_skip_rule(offer, "{{ assigned.answer }} != " + repr(offer))
survey.git.save("stores.ep", sync_coop=False)
```

Run `ep surveys show stores.ep`. In `data.balanced_allocations` look for
`east` and `west` with distinct state IDs. In `data.rules` check the
before rules on both draws. Two skip rules alone do not prove that the
branches are mutually exclusive. Check the actual assignments too.

## Rehearse the saved design

Run in the same directory with fresh local state. Four shoppers in
each store should split two and two, even if the stores alternate.
A global total of four and four would miss an imbalance within a store.

```python
from collections import Counter
from edsl import Agent, AgentList, Model, Survey

def answer(self, question, scenario):
    return self.traits["visit"] if question.question_name == "store" else "ok"

saved = Survey.git.load("stores.ep", sync_coop=False)
# All the questions between assignment and the closing comment are offers.
offers = saved.question_names[saved.question_names.index("assigned") + 1:-1]
people = AgentList()
for i, visit in enumerate(["East", "West"] * (2 * len(offers)) + ["Neither"]):
    person = Agent(traits={"respondent_id": str(i), "visit": visit})
    person.add_direct_question_answering_method(answer)
    people.append(person)

results = saved.by(people).by(Model("test")).run(
    cache=False, disable_remote_inference=True, disable_remote_cache=True,
    progress_bar=False, stop_on_exceptions=True,
)
counts = Counter()
assert len(results) == len(people)
for row in results:
    a = row.answer
    store = row.agent.traits["visit"].lower()
    active = [key for key in ("east", "west") if a.get(key) is not None]
    shown = [key for key in offers if a.get(key) == "ok"]
    if store == "neither":
        assert active == shown == [] and a["assigned"] == "none"
    else:
        assert active == [store] and shown == [a[store]] == [a["assigned"]]
        counts[store, a["assigned"]] += 1
    assert a["finish"] == "ok"
assert counts == Counter({(s, o): 2 for s in ("east", "west") for o in offers})
```

Use persistent state, a study-specific scope and stable respondent IDs
when fielding. Counts advance on reservation. Check completion and exposure
separately. Decide how to handle returning shoppers who change stores,
since each store tracks reservations independently.
