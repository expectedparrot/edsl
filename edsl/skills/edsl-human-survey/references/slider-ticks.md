# Give a slider an answer at each stop

Use a numerical question for the recorded value. Use Humanize to place the
stops at equal distances. This example asks respondents to rate difficulty
on a 1–7 scale with eight thumb positions. The two central positions both
submit 4. A blank slider stays unanswered.

```python
from edsl import QuestionNumerical, Survey
from edsl.coop.coop_humanize_schema import validate_humanize_schema

ticks = [1, 2, 3, 4, 4, 5, 6, 7]
rating = QuestionNumerical(
    "difficulty", "How difficult was the task?", min_value=1, max_value=7,
    max_decimal_places=0, allowed_values=sorted(set(ticks)),
)
survey = Survey([rating])
schema = {"questions": {"difficulty": {"format": {
    "type": "slider", "min": 1, "max": 7, "step": 1,
    "grid_intervals": len(ticks) - 1, "tick_values": ticks,
}}}}
validate_humanize_schema(survey, schema)
model = rating.create_response_model()
assert [model(answer=value).answer for value in ticks] == ticks
```

Test every position with the arrow keys. The fourth and fifth positions
should both display 4. Reloading a saved answer of 4 returns the thumb to
the first matching position. To test a scale that skips values, try four
positions at 0, 2, 3 and 5. The question must reject 1 and 4. Use a regular
numerical step for constant increments.

For a QSF import, compare the table in `data.slider_ticks` with the source
grid. Each interval adds one position after the minimum. Keep repeated
answers in the table when constructing the Humanize format.
