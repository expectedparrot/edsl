# Balance eligible services separately within each store

A shopper visits one store and reviews one service they used. To balance eligible services by store, give East and West independent counts. Randomize among eligible services within each group. If a shopper used neither service, ask only for closing comments after the screener.

The store determines **whose counts** guide a draw. The services determine **what can be drawn**. A separate counter for every combination of services would lose the contribution of shoppers who had only one choice.

## Build and save

For each store, guard the question that triggers its reservation. Filtering the review questions alone would still spend a reservation at the other store. Keep the same service IDs throughout.

```python
from edsl import QuestionCompute, QuestionFreeText, QuestionMultipleChoice, Survey
from edsl.sharedstate import SharedState, SharedStateMap, balanced_allocator, current
from edsl.sharedstate.balanced_allocation import allocation_answer_template

stores = ["East", "West"]
services = ["pickup", "delivery"]
store = QuestionMultipleChoice(question_name="store", question_text="Which store did you visit?",
                               question_options=stores)
used = QuestionMultipleChoice(question_name="used", question_text="Which services did you use?",
                              question_options=["Pickup", "Delivery", "Both", "Neither"])
pool = QuestionCompute(question_name="pool", result_type="json", question_text="""
    {{ ((["pickup"] if used.answer in ["Pickup", "Both"] else [])
      + (["delivery"] if used.answer in ["Delivery", "Both"] else [])) | tojson }}
""")
states = SharedStateMap(SharedState(review=balanced_allocator(services, with_eligibility=True)))

def reserve(site):
    draw = states.by("service-study-" + site).review
    return [
        draw.allocate(respondent_id=current.agent.respondent_id, eligible=pool.answer),
        draw.read(),
        QuestionCompute(question_name=site.lower(), result_type="text",
                        question_text=allocation_answer_template("review", 1)),
    ]

survey = Survey([
    store, used, pool, *reserve("East"), *reserve("West"),
    QuestionCompute(question_name="assigned", result_type="text", question_text=(
        "{{ 'none' if not pool.answer else (east.answer if store.answer == 'East' else west.answer) }}"
    )),
    QuestionFreeText(question_name="pickup", question_text="How was pickup?"),
    QuestionFreeText(question_name="delivery", question_text="How was delivery?"),
    QuestionFreeText(question_name="finish", question_text="Any other comments?"),
])
for site in stores:
    key = site.lower()
    survey.add_skip_rule(key, "{{ pool.answer }} == [] or {{ store.answer }} != " + repr(site))
    survey.add_stop_rule(key, "{{ " + key + ".answer }} not in {{ pool.answer }}")
for service in services:
    survey.add_skip_rule(service, "{{ assigned.answer }} != " + repr(service))
survey.git.save("reviews.ep", sync_coop=False)
```

Run `ep surveys show reviews.ep`. Check that the two entries in `data.balanced_allocations` share a `state_id`, have different `scope_group` values and both use `pool` as their `eligible_question`. Inspect the skip rules and test them. Separate counters alone cannot establish that only one runs.

## Rehearse both stores

Run in the same directory using fresh local state. First give everyone both choices so equal counts are possible. Then test each forced choice and the empty pool. Check which review was answered separately from the recorded assignment.

```python
from collections import Counter
from edsl import Agent, AgentList, Model, Survey

saved = Survey.git.load("reviews.ep", sync_coop=False)
options = {"Pickup": ["pickup"], "Delivery": ["delivery"],
           "Both": ["pickup", "delivery"], "Neither": []}

def answer(self, question, scenario):
    return self.traits.get("test_" + question.question_name, "ok")

def rehearse(cases):
    people = AgentList()
    for i, (site, choice) in enumerate(cases):
        person = Agent(traits={"respondent_id": f"{site}-{choice}-{i}", "test_store": site, "test_used": choice})
        person.add_direct_question_answering_method(answer)
        people.append(person)
    results = saved.by(people).by(Model("test")).run(
        cache=False, disable_remote_inference=True, disable_remote_cache=True,
        progress_bar=False, stop_on_exceptions=True,
    )
    assert len(results) == len(cases)
    counts = Counter()
    for row in results:
        a = row.answer
        site = row.agent.traits["test_store"].lower()
        allowed = options[row.agent.traits["test_used"]]
        assert a["pool"] == allowed and a["finish"] == "ok"
        active = [s for s in ("east", "west") if a.get(s) is not None]
        shown = [s for s in ("pickup", "delivery") if a.get(s) == "ok"]
        if allowed:
            assert active == [site] and a[site] in allowed
            assert shown == [a[site]] == [a["assigned"]]
            counts[site, a[site]] += 1
        else:
            assert active == shown == [] and a["assigned"] == "none"
    return counts

sites = ["East", "West"]
balanced = rehearse([(s, "Both") for s in sites] * 4)
assert balanced == Counter({(s.lower(), item): 2 for s in sites for item in options["Both"]})
rehearse([(s, choice) for s in sites for choice in ("Pickup", "Delivery", "Neither")])
```

When fielding, use stable respondent IDs and persistent state scoped to this study. Reservations can outnumber completed reviews. A forced choice can make counts unequal. A returning shopper retains their original reservation within a store, so stop if it no longer meets the eligibility rule.
