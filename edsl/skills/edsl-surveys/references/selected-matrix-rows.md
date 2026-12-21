# Shuffle matrix rows based on earlier checkbox selections

Ask which services a commuter used. On the next page ask about satisfaction
with those services. Then ask about interest in the remaining services.
Shuffle the rows separately in each grid. Skip a grid when it has no rows.

Use the same membership test for row visibility and for the skip rule.
Give each service a stable key. Keep both answer scales in their original
order. The screener must be on a page submitted before either grid. If this
sequence is one arm of a draw, apply its guard to all three pages so an
unassigned person never sees the interest grid.

Save the survey in an empty directory.

```python
from edsl import QuestionCheckBox, QuestionMatrix, Survey

services = {"bus": "Bus", "rail": "Train", "bike": "Bike share"}
used = QuestionCheckBox(
    question_name="used", question_text="Which services did you use last week?",
    question_options=list(services.values()),
)

def grid(name, prompt, operator):
    rows = [
        f"{key!r} if used is defined and {label!r} {operator} (used.answer or []) else none"
        for key, label in services.items()
    ]
    return QuestionMatrix(
        question_name=name, question_text=prompt,
        question_items="{{ [" + ", ".join(rows) + "] | reject('none') | list }}",
        item_labels=services, question_options=["Low", "Medium", "High"],
        randomize_items=True,
    )

study = Survey([
    used,
    grid("satisfaction", "Rate your satisfaction with each service.", "in"),
    grid("interest", "Rate your interest in trying each service.", "not in"),
])
for name in study.question_names:
    study.add_question_group(name, name, name + "_page")
for name, operator in [("satisfaction", "in"), ("interest", "not in")]:
    tests = [f"{label!r} {operator} ({{{{ used.answer }}}} or [])" for label in services.values()]
    study.add_skip_rule(name, "not (" + " or ".join(tests) + ")")
study.git.save("commute.ep", sync_coop=False)
```

Reopen the saved survey. Test every combination, including an empty
submission and all services selected. Check the keys and labels after
shuffling and confirm that two eligible rows can swap positions.

```python
from itertools import combinations
from edsl import Survey
from edsl.runner.question_resolution import resolve_question_data

study = Survey.git.load("commute.ep", sync_coop=False)
services = {"bus": "Bus", "rail": "Train", "bike": "Bike share"}
for size in range(4):
    for chosen in combinations(services, size):
        answers = {"used": [services[key] for key in chosen]}
        for name, keys in [("satisfaction", set(chosen)), ("interest", set(services) - set(chosen))]:
            index = study.question_names.index(name)
            skip, = study.rule_collection.applicable_rules(index, before_rule=True)
            assert skip.evaluate({"used.answer": answers["used"]}) == (not keys)
            if not keys:
                continue
            orders = set()
            for seed in range(8):
                view = resolve_question_data(study[name].to_dict(), answers, {}, item_randomization_seed=seed)
                assert set(view["question_items"]) == keys
                assert view["item_labels"] == {key: services[key] for key in keys}
                orders.add(tuple(view["question_items"]))
            assert len(keys) == 1 or len(orders) > 1
```

For names typed into text fields, see [conditional rows](conditional-matrix-rows.md).

## Follow up on a submitted matrix cell

Suppose the first grid asks whether each service was available. Ask for a
rating only for services marked Yes. Give each source row a stable identity.
Use a separate submission page for the ratings and derive both the row
condition and the empty-grid rule from the same cell.

```python
from edsl.surveys.in_page_conditions import MatrixCellSelected

cell = MatrixCellSelected(source="availability", row="Bus", option="Yes")
row_test = cell.template_test()
show_bus = cell.expression()
```

Use `row_test` in the conditional list above, in place of the checkbox
membership test. Use `show_bus` as the corresponding term in the skip
rule. If the first grid uses `item_labels`, pass its answer key as
`row`. For a checkbox matrix, pass `multiple=True` to both methods.
For deselection, use `selected=False` on both. Reopen the survey, leave
one row blank and check that its follow-up stays hidden. Change Yes to
No and check again with the old rating still present in the answer map.

A draw can shuffle whole groups of pages. Put the source and its follow-up
in consecutive blocks of one group and shuffle the groups together. Test
each possible group order. The follow-up must read its own group's grid.

For drawing a balanced subset of eligible services across respondents,
see the edsl-shared-state skill and its eligible-randomizers example.
