# Build balanced nested randomizers from a brief

Use nested balanced randomizers to evenly present two of three blocks across respondents and balance a second sample only inside one of those blocks.

Ask about two of three topics per person. When products is selected, ask
about two of three drinks. Balance both draws across respondents.
Only people who reach products count toward drink assignments. Shuffle both levels
and always finish with a comment box.

Use a separate `balanced_allocator` for each draw. Set the sample size
on the allocator. The block orders only shuffle the alternatives.
Sampling again in the block order could drop an assigned topic.
Keep the child reservation inside the products block and apply the
parent skip rule to the reservation itself as well as its questions.

## Build the survey

Run this Python example in a fresh directory. Use short option IDs without
`|` because the compute answers use that delimiter for exact membership.
The stop rules prevent an empty reservation from serving the wrong questions.

```python
from edsl import QuestionCompute, QuestionFreeText, Survey
from edsl.sharedstate import SharedState, SharedStateMap, balanced_allocator, current
from edsl.sharedstate.balanced_allocation import allocation_answer_template

def reserve(name, options):
    machine = balanced_allocator(options, sample_size=2)
    states = SharedStateMap(SharedState(**{name: machine}))
    draw = getattr(states.by("feedback"), name)
    return [
        draw.allocate(respondent_id=current.agent.respondent_id),
        draw.read(),
        QuestionCompute(question_name=name, result_type="text",
                        question_text=allocation_answer_template(name, 2)),
    ]

def ask(name):
    return QuestionFreeText(question_name=name, question_text=f"How was the {name}?")

drinks = ["tea", "coffee", "juice"]
survey = Survey([
    *reserve("topics", ["products", "service", "price"]),
    *reserve("beverages", drinks),
    *[ask(name) for name in drinks],
    ask("service"), ask("price"),
    QuestionFreeText(question_name="finish", question_text="What else should we know?"),
])

def omitted(draw, option):
    answer = "{{ " + draw + ".answer if " + draw + " else None }}"
    return f"'|{option}|' not in ({answer} or '')"

for draw in ["topics", "beverages"]:
    survey.add_stop_rule(draw, "not {{ " + draw + ".answer }}")
skip_products = omitted("topics", "products")
survey.add_skip_rule("beverages", skip_products)
for name in drinks:
    survey.add_skip_rule(name, f"({skip_products}) or ({omitted('beverages', name)})")
for name in ["service", "price"]:
    survey.add_skip_rule(name, omitted("topics", name))

survey.randomize_block_order("sections", {
    "products": ["beverages", *drinks], "staff": ["service"], "cost": ["price"],
})
survey.randomize_block_order("items", {name: [name] for name in drinks})
survey.git.save("balanced.ep", sync_coop=False)
```

## Check the saved design

```sh
ep surveys show balanced.ep
```

Check `data.balanced_allocations` for two different state IDs, one anchored
at `topics` and one at `beverages`. Each should have three alternatives and
`sample_size` equal to 2. Check `data.question_order.blocks` for the
`products` block. It must start with `beverages`. Verify that
`data.block_order_parents.items` has parent order `sections` and parent
block `products`. This describes the shuffle. Use `data.rules` to check
the skip condition. A scripted path alone cannot verify counter updates.

## Rehearse nine respondents locally

Run this block in the directory containing `balanced.ep`. It works in a fresh
Python session and uses scripted answers. No model credentials are needed.

```python
from collections import Counter
from edsl import Agent, AgentList, Model, Survey

drinks = ["tea", "coffee", "juice"]

def answer(self, question, scenario):
    return "ok"

people = AgentList()
for i in range(9):
    person = Agent(traits={"respondent_id": str(i)})
    person.add_direct_question_answering_method(answer)
    people.append(person)

saved = Survey.git.load("balanced.ep", sync_coop=False)
results = saved.by(people).by(Model("test")).run(
    cache=False, disable_remote_inference=True, disable_remote_cache=True,
    progress_bar=False, stop_on_exceptions=True,
)
counts = Counter()
for row in results:
    answers = row.answer
    topics = set(answers["topics"].strip("|").split("|"))
    reached = "products" in topics
    assert len(topics) == 2 and answers["finish"] == "ok"
    assert bool(answers.get("beverages")) == reached
    chosen = set(answers["beverages"].strip("|").split("|")) if reached else set()
    assert len(chosen) == (2 if reached else 0)
    expected = (topics - {"products"}) | chosen
    assert {q for q in ["service", "price", *drinks] if answers.get(q) == "ok"} == expected
    counts.update(topics)
    counts.update(chosen)
assert counts == Counter(products=6, service=6, price=6, tea=4, coffee=4, juice=4)
writes = Counter(
    event["target"]
    for binding in results.shared_state["bindings"]
    for event in binding["events"] if event["kind"] == "write"
)
assert writes == Counter(topics=9, beverages=6)
```

With fresh counts, nine respondents make 18 topic reservations.
Six reach products and make 12 drink reservations. In a live study,
use a stable, nonempty `respondent_id` for each person. Retain the saved
survey and persistent backend across retries. Counts measure reservations
at entry. Check actual exposure separately if respondents can leave early.
