# Shuffle matrix rows while keeping a fixed reference row

## Shuffle a table with a rating and comment in every row

Use stable row labels and column keys. Each interview gets one permutation
of the rows. The two columns stay together. Keep Overall last.

```sh
ep surveys create --question-type side_by_side --question-name compare --question-text "Rate each service" --question-item Delivery --question-item Returns --question-item Support --question-item Overall --param 'question_columns=[{"key":"rating","label":"Quality","kind":"radio","options":["Good","Poor"]},{"key":"notes","label":"Why","kind":"text","fields":[{"key":"comment","label":"Comment"}]}]' --param randomize_items=true --param 'items_to_pin=["Overall"]' --output compare.ep
ep surveys show compare.ep
```

```python
from edsl import Survey
from edsl.runner.question_resolution import resolve_question_data

table = Survey.git.load("compare.ep", sync_coop=False)["compare"]
seen = set()
for seed in range(12):
    data = resolve_question_data(table.to_dict(), {}, {}, item_randomization_seed=seed)
    assert data["question_items"][-1] == "Overall"
    assert [column["key"] for column in data["question_columns"]] == ["rating", "notes"]
    seen.add(tuple(data["question_items"]))
assert len(seen) > 1
```

The answer for Delivery is stored under `Delivery` regardless of its
position. Check `randomization.matrix_row_orders` and
`randomization.matrix_row_seeds` in results and refresh a Coopr page to
confirm the order stays fixed for that respondent.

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

For a filtered grid, supply `row_rules` keyed by stable item ID. For example,
`row_rules={"row_2": "{{ include.answer }} == 'Yes'"}` counts that row only
when the respondent chose Yes. Use the same visibility condition in the
grid. After changing the controller, verify that a stale selection no longer
counts. An entirely hidden grid must fail even a test for zero.

Use `matrix_column_condition` after submission for either kind of grid.
Pass the saved column label. An omitted row contributes zero and a skipped
matrix matches no comparison. For QSF `SelectableAnswer`, test whether at
least one row selected that option. For `SelectedAnswerCount`, compare the
number of matching rows with the threshold. Exercise both sides of the
threshold, an edit to the prior answer and a skipped visit. Keep this
separate from a live per-cell condition on the same page.

## Pictures in matrix rows

To ask people to rate two maps in random order, assign each map a
stable row key. Put the picture and any visible caption in
`item_content`. Each `field` names a scenario image. Optional `width`
and `height` are positive pixel counts.

```python
from edsl import FileStore, QuestionMatrix, Scenario, ScenarioList, Survey

maps = QuestionMatrix(
    question_name="maps",
    question_text="How easy is each map to read?",
    question_items=["first", "second"],
    question_options=["Easy", "Hard"],
    item_content={
        "first": [{"field": "north", "width": 180}, "Map"],
        "second": [{"field": "south", "width": 180}, "Map"],
    },
    randomize_items=True,
)
survey = Survey([maps])
pictures = ScenarioList([Scenario({
    "north": FileStore("north.png"),
    "south": FileStore("south.png"),
})])
```

Pass the scenarios with the survey to Humanize or use
`survey.by(pictures)` for model interviews. The answer
`{"first": "Easy", "second": "Hard"}` rates the north map Easy even
if it appears second. Check both orders and reload before submitting.
Use plain text captions and supply content for every row. Omit
`item_labels` when using `item_content`.
