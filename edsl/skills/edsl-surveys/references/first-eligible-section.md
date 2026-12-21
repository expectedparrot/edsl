# Ask a shared question once in the first eligible shuffled section

A commuter can select any combination of bus, train and ferry. Shuffle
their service sections. Ask about each service they used, but ask about
the cost of the whole trip just once, after the first service rating.
If the commuter leaves cost blank, keep going. If they select no
services, omit cost altogether.

## Build and save

Save the survey and its Humanize settings together in an empty directory.
Use `commute.json` as the Humanize schema when deploying. It makes the
checklist and all three copies of the cost question optional.

Give each section its own copy of the optional prompt. Before any section
starts, choose the eligible service with the smallest planned position.
A skipped section still has a position. Filter it out using the same
checklist used for the ratings. Position four is beyond all three services
and supplies an empty result when none qualify.

```python
import json
from pathlib import Path
from edsl import QuestionCheckBox, QuestionCompute, QuestionFreeText, Survey

services = ["Bus", "Train", "Ferry"]
used = QuestionCheckBox(
    question_name="used", question_text="Which services did you use?",
    question_options=services,
)
first = QuestionCompute(
    question_name="first_service", result_type="text",
    question_text="""{{ ([(4, '')]
        + ([(run.block_positions['travel']['bus'], 'Bus')]
           if used and used.answer is sequence and 'Bus' in used.answer else [])
        + ([(run.block_positions['travel']['train'], 'Train')]
           if used and used.answer is sequence and 'Train' in used.answer else [])
        + ([(run.block_positions['travel']['ferry'], 'Ferry')]
           if used and used.answer is sequence and 'Ferry' in used.answer else []))
        | min | last }}""",
)
items = [used, first]
blocks = {}
for service in services:
    key = service.lower()
    blocks[key] = [key, key + "_cost"]
    items.append(QuestionFreeText(
        question_name=key, question_text=f"How was the {key} service?",
    ))
    items.append(QuestionFreeText(
        question_name=key + "_cost", question_text="How much did the whole trip cost?",
    ))
items.append(QuestionFreeText(question_name="finish", question_text="Any comments?"))
survey = Survey(items)
for name in survey.question_names:
    survey.add_question_group(name, name, name + "_page")
survey.randomize_block_order("travel", blocks)
for service in services:
    key = service.lower()
    survey.add_skip_rule(key, repr(service) + " not in ({{ used.answer }} or [])")
    survey.add_skip_rule(key + "_cost", "{{ first_service.answer }} != " + repr(service))
survey.git.save("commute.ep", sync_coop=False)
settings = {
    "survey": {"presentation": "group"},
    "questions": {
        "used": {"optional": True},
        **{key + "_cost": {"optional": True} for key in blocks},
    },
}
Path("commute.json").write_text(json.dumps(settings))
```

## Rehearse all 48 paths

Reopen the package. Check each of the eight possible selections in all
six orders. Leave every cost answer absent to catch accidental repeats.

```python
import json
from pathlib import Path
from itertools import product
from edsl.coop.coop_humanize_schema import validate_humanize_schema
from edsl import Survey
from edsl.surveys.question_plan import block_positions

saved = Survey.git.load("commute.ep", sync_coop=False)
settings = json.loads(Path("commute.json").read_text())
validate_humanize_schema(saved, settings)
orders = set()
for seed in range(128):
    plan = saved.draw_question_plan(order_seed=seed)
    order = tuple(plan["block_order"]["travel"])
    if order in orders:
        continue
    orders.add(order)
    for flags in product([False, True], repeat=3):
        expected = [key for key, include in zip(order, flags) if include]
        choices = sorted(key.title() for key in expected)
        first = saved["first_service"].answer_question_directly({
            "used": {"answer": choices},
            "run": {"block_positions": block_positions(plan["block_order"])},
        })["answer"]
        answers = {"used.answer": choices, "first_service.answer": first}
        visible = []
        for name in plan["order"]:
            index = saved.question_names.index(name)
            if name != "first_service" and not saved.rule_collection.skip_question_before_running(index, answers):
                visible.append(name)
        if expected:
            expected.insert(1, expected[0] + "_cost")
        assert visible == ["used", *expected, "finish"]
assert len(orders) == 6
```

For analysis, use `first_service` to select the matching cost column.
An empty response in that column means the person left the prompt blank.
This design assumes a full shuffle with eligibility settled up front and
no early exits. If an intervening answer can hide the prompt, the plan
alone cannot tell you whether the respondent saw it.
