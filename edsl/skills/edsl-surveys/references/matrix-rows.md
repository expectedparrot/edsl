# Shuffle matrix rows while keeping a fixed reference row

Ask about activities for three days. Each day can have several activities.
Keep Tuesday in the middle, shuffle Monday and Wednesday, and keep the
activity columns in their original order. Run in an empty directory.

```sh
ep surveys create --question-type checkbox_matrix --question-name activities --question-text "Which activities did you do each day?" --question-item Monday --question-item Tuesday --question-item Wednesday --option Walking --option Cycling --param randomize_items=true --param 'items_to_pin=["Tuesday"]' --output week.ep
ep surveys show week.ep
```

Use `matrix` for one rating per row. Both types use `randomize_items` and
`items_to_pin`. Leave out the pins to shuffle the entire grid. Reopen the
package and check the actual row orders and the saved column order.

```python
from edsl import Survey
from edsl.runner.question_resolution import resolve_question_data

survey = Survey.git.load("week.ep", sync_coop=False)
grid = survey["activities"]
seen = set()
for seed in range(12):
    view = resolve_question_data(grid.to_dict(), {}, {}, item_randomization_seed=seed)
    assert view["question_options"] == ["Walking", "Cycling"]
    seen.add(tuple(view["question_items"]))
assert seen == {("Monday", "Tuesday", "Wednesday"), ("Wednesday", "Tuesday", "Monday")}
```

Read selections by their row label, even after shuffling. For example, a
respondent can return `{"Monday": ["Walking", "Cycling"], "Tuesday": [], "Wednesday": ["Walking"]}`.
When analyzing order effects, keep `randomization.matrix_row_orders` alongside the answers.
