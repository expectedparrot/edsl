# Shuffle matrix rows while keeping a fixed reference row

## Flip two statements and shuffle the others

Use a single-answer matrix. Keep the last row fixed, flip the first pair as
a unit, and shuffle the middle two independently. Give the columns and
the first pair one direction per attempt.

```sh
ep surveys create --question-type matrix --question-name service --question-text "Rate each aspect" --question-item Speed --question-item Care --question-item Cost --question-item Access --question-item Overall --option Poor --option Good --param randomize_items=true --param 'items_to_pin=["Overall"]' --param 'items_to_reverse=["Speed","Care"]' --param consistent_item_reversal=true --output service.ep
ep surveys set-scale-direction-randomization service.ep --question service --consistent
ep surveys show service.ep
```

Check `items_to_reverse`, `consistent_item_reversal` and the
`shared_forward_reverse` policy. Repeat `--question` for other grids
or fixed choice lists sharing the same direction. Verify that whenever
Good comes first, Care precedes Speed. Overall stays last. Check
`randomization.matrix_row_orders` and `randomization.scale_directions`
in Results. Only the direction is shared. Each shuffle uses a separate seed.

## Keep a reference row in place

Shuffle days in an activity grid and keep Tuesday second. Each day can have
several activities. Shuffle Monday and Wednesday and keep the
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

# Ask for details only after two or more days of walking.
from edsl import QuestionFreeText
from edsl.surveys.rules import matrix_column_condition

follow = QuestionFreeText(question_name="walks", question_text="Where did you walk?")
study = Survey([grid, follow])
study.add_question_group("activities", "activities", "week")
study.add_question_group("walks", "walks", "details")
eligible = matrix_column_condition(grid, "Walking", ">=", 2)
study.add_skip_rule("walks", f"not ({eligible})")
study.git.save("walks.ep", sync_coop=False)
saved = Survey.git.load("walks.ep", sync_coop=False)
first = saved.next_group()
assert first["question_names"] == ["activities"]
for answer, expected in [
    ({"Monday": ["Walking", "Cycling"], "Wednesday": ["Walking"]}, True),
    ({"Tuesday": ["Walking", "Cycling"]}, False),
    (None, False),
]:
    page = saved.next_group(first["group_name"], {"activities": answer})
    assert page["is_end"] == (not expected)
    if expected:
        assert page["question_names"] == ["walks"]
```

Read selections by their row label, even after shuffling. For example, a
respondent can return `{"Monday": ["Walking", "Cycling"], "Tuesday": [], "Wednesday": ["Walking"]}`.
When analyzing order effects, keep `randomization.matrix_row_orders` alongside the answers.


## Check a matrix column condition

Use `matrix_column_condition` after submission for either kind of grid.
Pass the saved column label. An omitted row contributes zero and a skipped
matrix matches no comparison. For QSF `SelectableAnswer`, test whether at
least one row selected that option. For `SelectedAnswerCount`, compare the
number of matching rows with the threshold. Exercise both sides of the
threshold, an edit to the prior answer and a skipped visit. Keep this
separate from a live per-cell condition on the same page.
