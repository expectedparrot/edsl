# Collect a freehand drawing or sketch a graph

Use a blank pad for an open sketch. Qualtrics uses the same Draw / Signature
selector for graphs, signatures and initials. Preserve the prompt. A signature
field collects marks from the person using the form. It cannot verify identity.
Use a synthetic trend to test the pad. Never substitute a simulated mark for
a participant's signature.

```python
from edsl import QuestionDrawing, Survey
from edsl.coop.coop_humanize_schema import validate_humanize_schema

sketch = QuestionDrawing("trend", "Sketch the trend you expect.")
survey = Survey([sketch])
schema = {"questions": {"trend": {
    "drawing_size": "large",
    "show_background_text": False,
    "optional": False,
}}}
survey.git.save("trend.ep", sync_coop=False)
saved = Survey.git.load("trend.ep", sync_coop=False)
validate_humanize_schema(saved, schema)
marks = {"strokes": [{"points": [[10, 20], [50, 70], [90, 60]]}]}
assert saved["trend"].render_drawing(marks).mime_type == "image/svg+xml"
```

Run `ep surveys show trend.ep` and look for `data.drawing_questions`.
Pass the schema separately to Humanize. Set `drawing_size` to `small`,
`medium` or `large`. The hint disappears when drawing starts. Clearing
all marks restores the blank state. An optional pad can be skipped.
A submitted drawing must contain strokes.

For a graph with axes, set `background="cartesian"` and supply `x_range`
and `y_range`. Give each required curve a name in `lines`. Use
`initial_lines` for locked history. Keep strokes in order and render
against the saved drawing definition when bounds vary by respondent.
Run `ep schema show drawing` to check the constructor inputs.
