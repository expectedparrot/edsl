# Stratified randomization from a brief

Balance assignments within groups by using a separate allocator for each group.

Balance offers independently within each store. Ask shoppers whether they
visited East or West. Show one offer to each shopper from those stores. Anyone
who visited neither skips both offers. Everyone sees the closing question.

Use independent reservation counts for the two stores. If people instead
share counts and differ only in which offers they can receive, use the
[eligible pool example](eligible-randomizers.md).

## Build the survey

Run this in a fresh directory. The skip rule on each computed draw
prevents a reservation in the other store. Read the store answer again when combining the draws. Testing the
truthiness of a skipped question can select a reference to the question
instead of an answer.

```python
from edsl import QuestionCompute, QuestionFreeText, QuestionMultipleChoice, Survey
from edsl.sharedstate import SharedState, SharedStateMap, balanced_allocator, current
from edsl.sharedstate.balanced_allocation import allocation_answer_template

offers = ["delivery", "discount"]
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
    QuestionFreeText(question_name="delivery", question_text="Would you use free delivery?"),
    QuestionFreeText(question_name="discount", question_text="Would you use a 10% discount?"),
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

people = AgentList()
for i, visit in enumerate(["East", "West"] * 4 + ["Neither"]):
    person = Agent(traits={"respondent_id": str(i), "visit": visit})
    person.add_direct_question_answering_method(answer)
    people.append(person)

saved = Survey.git.load("stores.ep", sync_coop=False)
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
    shown = [key for key in ("delivery", "discount") if a.get(key) == "ok"]
    if store == "neither":
        assert active == shown == [] and a["assigned"] == "none"
    else:
        assert active == [store] and shown == [a[store]] == [a["assigned"]]
        counts[store, a["assigned"]] += 1
    assert a["finish"] == "ok"
assert counts == Counter({(s, o): 2 for s in ("east", "west")
                          for o in ("delivery", "discount")})
```

Use persistent state, a study-specific scope and stable respondent IDs
when fielding. Counts advance on reservation. Check completion and exposure
separately. Decide how to handle returning shoppers who change stores,
since each store tracks reservations independently.
