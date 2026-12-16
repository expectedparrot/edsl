# Branch on a heat map click

Ask a respondent to click the left or right half of an image. Reject clicks
outside both boxes and ask a follow-up only for the left box. Keep the boxes
private on the respondent page. Region numbers start at zero and follow
the order in the question, even when the display names repeat.

## Create and rehearse

This small fixture uses the built-in example raster. Replace it with a
`FileStore` for your study and specify the coordinate system used to draw
the polygons. Use the image's top left as the origin. The browser scales
the coordinates back to those dimensions.

```python
from edsl import QuestionImageClick, QuestionFreeText, Survey
from pydantic import ValidationError

def box(x):
    return {"name": f"box_{x}", "polygons": [[
        {"x": x, "y": 10}, {"x": x + 30, "y": 10},
        {"x": x + 30, "y": 90}, {"x": x, "y": 90},
    ]]}

pick = QuestionImageClick(
    "pick", "Choose a side.", QuestionImageClick.example().stimulus_file(),
    image_width=100, image_height=100, max_clicks=1,
    regions=[box(10), box(60)], required_region_groups=[[0, 1]],
)
survey = Survey([
    pick,
    QuestionFreeText(question_name="left", question_text="What caught your eye on the left?"),
    QuestionFreeText(question_name="finish", question_text="Any other comments?"),
])
survey.add_skip_rule("left", "not (" + pick.region_condition(0) + ")")
survey.git.save("sides.ep", sync_coop=False)
saved = Survey.git.load("sides.ep", sync_coop=False)
for x, target in [(10, "left"), (32.5, "left"), (75, "finish")]:
    points = [{"x": x, "y": 50}]
    saved["pick"].response_model(answer=points)
    assert saved.next_question_with_instructions("pick", {"pick": points}).question_name == target
try:
    saved["pick"].response_model(answer=[{"x": 50, "y": 50}])
except ValidationError:
    pass
else:
    raise AssertionError("The gap should fail validation")
```

Run `ep surveys show sides.ep`. Inspect `data.image_click_questions`.
Use `required_region_groups=[[0], [1]]` and `max_clicks=2` to require
hits in both regions. A point on a boundary counts, and one point can
belong to overlapping regions. Use `min_clicks=2` if you also require
two clicks. The answer preserves the order of the coordinates.
`saved["pick"].region_hits(points)` returns a Boolean for each region.

## Inline prompts

For the question named `pick` above, use the following rules in
`survey.custom_css` in the Humanize configuration.

```css
.edsl-survey-item[data-question-name="pick"] .edsl-image-click-question {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    column-gap: 1rem;
}
.edsl-survey-item[data-question-name="pick"] .edsl-image-click-question > button {
    max-width: 100%;
    height: auto;
    flex: 0 0 auto;
}
```

Click once at a known position, narrow the window and check the marker.
The image can wrap onto a separate line. The same point should trigger
the same follow-up. For a QSF, check `data.inline_maps` and
`data.archived_inline_maps` in the import receipt.

For Qualtrics imports, check the source raster version, region order,
click limits and saved predicates. Rehearse clicks inside each region
and in the gaps. Inspect missing region references in the report.

For a scoring brief, give each polygon a flag initialized to zero. Set it
to one when `pick.region_condition(index)` matches. Sum the flags after the
last test. Click the same polygon twice to verify it earns one point, then
click two separate polygons. A guard on a later score must use the value
computed on that path. Check the skipped path separately.

In a QSF report, `inactive_regions` lists extra branch tests beyond the
last available polygon in a complete zero-based sequence. They award no
points. Check the source image and region definitions with the author.
A missing region in required click validation still needs review.

## Compute a distance from two clicks

Use original image coordinates for both points. The first QSF click maps to
index zero in the EDSL answer. This example checks a 3-4-5 triangle.

```python
from edsl import QuestionCompute, QuestionImageClick, Survey

points = QuestionImageClick(
    question_name="points",
    question_text="Mark the two endpoints in order.",
    image=QuestionImageClick.example().stimulus_file(),
    image_width=100, image_height=100, min_clicks=2, max_clicks=2,
)
distance = QuestionCompute(
    question_name="distance",
    question_text="""{{ ((points.answer[1].x - points.answer[0].x) ** 2
                      + (points.answer[1].y - points.answer[0].y) ** 2) ** 0.5
                      if points and points.answer and points.answer | length == 2 else '' }}""",
)
survey = Survey([points, distance])
answer = [{"x": 1, "y": 2}, {"x": 4, "y": 6}]
assert survey["distance"].answer_question_directly({"points": {"answer": answer}})["answer"] == 5
```

For a QSF import, find `image_calculation` in `data.field_calculations`.
Compare each operand with the visit that supplies the points. Try a retry and
a skipped retry. If two retry branches both run, use the last reached answer.
A missing point, a negative square root input or a zero denominator leaves a
blank result. Check that this matches the intended route before launch.
