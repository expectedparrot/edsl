# Convert a score to a percentage and branch on the rounded result

Ask two questions about a trip in a grid with shuffled rows. Each answer
earns one to five points. Show a follow-up at 63 percent or higher.
Keep the points and the percentage in separate columns. A raw total of
seven is 62.5 percent of the way from two to ten and rounds to 63.

## Build the survey

Use row names to read the answers. Require both rows before interpreting
a score. The lookup below leaves an incomplete grid blank and the follow-up
hidden. Choose the missing-answer rule explicitly for your own design.

```python
from edsl import QuestionMatrix, QuestionFreeText, Survey
from edsl.questions import QuestionCompute

grid = QuestionMatrix(
    question_name="ride", question_text="How was your ride?",
    question_items=["Speed", "Comfort"],
    question_options=["Poor", "Fair", "OK", "Good", "Great"],
    randomize_items=True,
)
points = {label: i for i, label in enumerate(grid.question_options, 1)}
raw = QuestionCompute(
    question_name="points", result_type="text",
    question_text="{{ " + repr(points) + "[ride.answer['Speed']] + "
                  + repr(points) + "[ride.answer['Comfort']] "
                  "if ride.answer is mapping and 'Speed' in ride.answer "
                  "and 'Comfort' in ride.answer else '' }}",
)
percentages = {str(n): str(((n - 2) * 100 + 4) // 8) for n in range(2, 11)}
pct = QuestionCompute(
    question_name="percent", result_type="text",
    question_text="{{ " + repr(percentages) + ".get(points.answer, '') }}",
)
survey = Survey([grid, raw, pct, QuestionFreeText("detail", "What went well?")])
survey.add_skip_rule("detail", "{{ percent.answer }} not in ['63', '75', '88', '100']")
survey.git.save("ratings.ep", sync_coop=False)
```

## Check the saved survey

```python
from edsl import Survey
from edsl.surveys.base import EndOfSurvey

saved = Survey.git.load("ratings.ep", sync_coop=False)
assert saved["ride"].randomize_items
for grid, total, expected, show in [
    ({"Comfort": "Poor", "Speed": "Poor"}, "2", "0", False),
    ({"Speed": "Good", "Comfort": "Fair"}, "6", "50", False),
    ({"Comfort": "OK", "Speed": "Good"}, "7", "63", True),
    ({"Speed": "Great", "Comfort": "Great"}, "10", "100", True),
    ({"Comfort": "Great"}, "", "", False),
]:
    ctx = {"ride": {"answer": grid}}
    ctx["points"] = saved["points"].answer_question_directly(ctx)
    assert ctx["points"]["answer"] == total
    value = saved["percent"].answer_question_directly(ctx)["answer"]
    assert value == expected
    target = saved.next_question("percent", {"percent.answer": value})
    assert (target != EndOfSurvey) == show
```

After a QSF import, use `data.score_percentages` to match each raw
`field_inputs` name to its replacement in `fields`. Check `score_ranges`
and the cutoff. The importer treats a missing grade as zero and rounds
half points away from zero. Verify those choices against the source study,
especially for incomplete grids. The example above chooses a different
missing-answer rule. A later [conditional replacement](score-snapshots.md)
must preserve the prior value when the branch is skipped.
