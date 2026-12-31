# Shuffle numeric rows and show a running total

Ask how many minutes someone spent on the bus and train yesterday. Show
both boxes on one page in either order. Ask about walking on a separate
page that can come first or last. The total covers only the two boxes.
Each answer must be between 0 and 1440 minutes. There is no required sum.

## Build the survey

Group the pages first. Shuffle only the positions occupied by the two
boxes. Then move the entire page as a unit with a second order. Keep the
unit in each question for model respondents. For people, save a shared
heading and the unit beside each input in a separate Humanize file.

```python
import json
from pathlib import Path
from edsl import QuestionNumerical, Survey

modes = {"bus": "Bus", "train": "Train", "walk": "Walking"}
survey = Survey([
    QuestionNumerical(question_name=name, min_value=0, max_value=1440,
                      question_text=f"Minutes spent travelling yesterday by mode ({label})?")
    for name, label in modes.items()
])
survey.add_question_group("bus", "train", "transit")
survey.add_question_group("walk", "walk", "walking")
survey.randomize_question_order("rows", ["bus", "train"], fixed_page_slots=True)
survey.randomize_block_order("pages", {"rides": ["bus", "train"], "foot": ["walk"]})
schema = {
    "survey": {"presentation": "group"},
    "questions": {
        name: {"format": {
            "type": "numeric_row", "group": "transit",
            "heading": "How long did you spend on each service yesterday?",
            "label": modes[name], "suffix": "minutes",
            "layout": "vertical", "show_total": True,
        }} for name in ("bus", "train")
    },
}
survey.git.save("travel.ep", sync_coop=False)
Path("travel.json").write_text(json.dumps(schema, indent=2))
```

## Verify both levels after reopening

Run `ep surveys show travel.ep` and inspect `data.question_order`.
Run `ep humanize schema validate --survey travel.ep --schema travel.json`.
The four expected paths put walking at either end. Check the served
pages so that a split pair will fail even if the flat order looks right.

```python
import json
from pathlib import Path
from edsl import Survey
from edsl.coop.coop_humanize_schema import validate_humanize_schema

saved = Survey.git.load("travel.ep", sync_coop=False)
schema = json.loads(Path("travel.json").read_text())
validate_humanize_schema(saved, schema)
answers = {"bus": 0, "train": 12.5, "walk": 5}
seen = set()
for seed in range(64):
    order = saved.draw_question_plan(order_seed=seed)["order"]
    first = saved.next_group(answers={}, order=order)
    submitted = {name: answers[name] for name in first["question_names"]}
    second = saved.next_group(first["group_name"], submitted, order=order)
    pages = tuple(tuple(page["question_names"]) for page in (first, second))
    seen.add(pages)
    for page in pages:
        if "bus" in page:
            assert sum(answers[name] for name in page) == 12.5
assert seen == {(pair, ("walk",)) for pair in [("bus", "train"), ("train", "bus")]} | {
    (("walk",), pair) for pair in [("bus", "train"), ("train", "bus")]
}
```

In a browser, enter 0 for Bus and 12.5 for Train. Confirm the total is
12.5 in either order and that walking is excluded. Use `prefix` for a
leading currency symbol, or `layout="horizontal"` for side-by-side boxes.
Keep heading, layout and total settings identical within a form.

For a QSF import, `data.numeric_rows` maps source choice IDs to answer
names for each occurrence. Always read the named answer, regardless of
position. A required sum across rows needs additional validation. Do not
substitute this display-only total for that constraint.

## Require only some boxes

For a duration with separate years and months, give the two numerical
questions the same group and heading. Set `optional: true` on years and
`optional: false` on months in the Humanize question settings. Turn off
`show_total` because the units differ. Check that blank months block
submission and zero months pass. If screening for zero years and fewer
than four months, test both zero and blank years. Only an explicit zero
satisfies that comparison.

On QSF import, match `data.numeric_rows[].required_choice_ids` to the
source keys in `numeric_rows`.

## Let either field meet a minimum

For a duration entered in years and months, accept either field at 0.1
or above. Both boxes can be optional individually. Put the same threshold
in each row format and save the Humanize schema with the survey.

```python
import json
from pathlib import Path
from edsl import QuestionNumerical, Survey
from edsl.coop.coop_humanize_schema import validate_humanize_schema

duration = Survey([
    QuestionNumerical(question_name=name, question_text=f"Duration in {name}?", min_value=0)
    for name in ("years", "months")
])
duration.add_question_group("years", "months", "duration")
settings = {
    "survey": {"presentation": "group"},
    "questions": {
        name: {"optional": True, "format": {
            "type": "numeric_row", "group": "duration", "heading": "How long?",
            "label": name.title(), "at_least_one_min": 0.1,
        }} for name in duration.question_names
    },
}
validate_humanize_schema(duration, settings)
duration.git.save("duration.ep", sync_coop=False)
Path("duration.json").write_text(json.dumps(settings))
```

Run `ep humanize schema validate --survey duration.ep --schema duration.json`.
In Coopr, enter 0.1 in either box and leave the other blank. Either way
the page should advance. Clear both boxes or enter 0.09 twice and check
that submission fails. This is a Humanize page rule. Separate numerical
answers in a model interview need a check on the collected values.

On import, inspect `at_least_one_min` in `data.numeric_rows` or
`data.archived_numeric_rows`. Preserve source row IDs when the order changes.
