# Choose a paper question by the answer you need

Choose the EDSL type from the value you want in Results. Then choose how the respondent should mark the page. For an existing survey, keep its question names, wording and answer domains. Put layout choices in `questions.NAME.paper` in the Humanize schema. The CLI accepts `--paper-layout NAME=LAYOUT` for the named layouts below.

Live Humanize forms don't accept `extract`, `markdown`, `matrix_with_text` or `pydantic`. The tables mark them **local only**: use them for proofs and forms read with `ep jobs read-scans`.

## Numbers, intervals and ratings

| Research goal | EDSL type | Python class | What to print |
| --- | --- | --- | --- |
| Record an exact amount, score or estimate | `numerical` | `QuestionNumerical` | Write a number. For a fixed-width unsigned integer, use `paper.digits` from 1 to 12. A slider prints an X scale by default. Choose `bubbles` for explicit steps or `lines` for a precise write-in. |
| Record a lower and upper bound | `numerical_range` | `QuestionNumericalRange` | Write both endpoints, use `bracket` for one interval on a line, or use two scales with `x` or `bubbles`. Results keep `min` and `max`. |
| Rate one item on labeled numeric options | `linear_scale` | `QuestionLinearScale` | Use the default bubbles or choose `x` to snap to the nearest rating. Matching short scales can share a header on cards. |
| Rate agreement from strongly disagree to strongly agree | `likert_five` | `QuestionLikertFive` | Bubbles preserve the five labels. With `x`, the nearest label is the answer. |
| Divide a fixed total across options | `budget` | `QuestionBudget` | Use amount boxes or `lines`. Enter zero for unused options and check the total. |
| Assign probabilities to outcomes | `distribution` | `QuestionDistribution` | Write percentages or use `histogram` for one bubble per column in ten-point steps. Enter zeros. Printed percentages total 100. Results store fractions totaling 1. |
| Record quantity at each price | `demand` | `QuestionDemand` | Write a quantity on each price row. Use zero for none. |

Choose a numerical slider when 73 and 75 are different possible answers. Set `questions.score.format` to `{"type":"slider","min":0,"max":100,"step":1}`. With a step of 5 the scanner rounds 73 to 75. Crossings near a rounding boundary go to review. Choose a write-in when a small difference matters more than quick marking.

## Choices and tables

| Research goal | EDSL type | Python class | What to print |
| --- | --- | --- | --- |
| Ask a binary question | `yes_no` | `QuestionYesNo` | One bubble for Yes and one for No. |
| Pick one option | `multiple_choice` | `QuestionMultipleChoice` | One bubble per choice. |
| Pick one option or specify another | `multiple_choice_with_other` | `QuestionMultipleChoiceWithOther` | Include an Other bubble and a write-in. Check both together. |
| Print an existing short dropdown | `dropdown` | `QuestionDropdown` | Expand up to 20 fixed choices. The answer is a one-element list. |
| Pick several options | `checkbox` | `QuestionCheckBox` | Mark every applicable option within the selection limits. |
| Pick several and add missing options | `checkbox_with_other` | `QuestionCheckBoxWithOther` | Include an Other bubble and a comma-separated write-in. |
| Pick exactly K without ordering | `top_k` | `QuestionTopK` | Fill K distinct bubbles. |
| Put selections in order | `rank` | `QuestionRank` | Use a rank grid or `boxes` for handwritten ranks. Use each rank once. Leave unranked items blank. |
| Give one rating per row | `matrix` | `QuestionMatrix` | Print the same choice columns for each row. A matrix with `item_labels`, `column_labels` or `cell_labels` is answered online. |
| Choose several time slots per day | `checkbox_matrix` | `QuestionCheckboxMatrix` | Use days as rows and discrete slots as columns. Mark each available slot. A grid with `item_labels` or `column_labels` is answered online. |
| Rate rows and explain selected items | `matrix_with_text` | `QuestionMatrixWithText` | **Local only.** Add comment lines to the rows designated by the survey author. For a live form, use `matrix` with a separate `free_text` question. |
| Mix choices, numbers and text in one row | `side_by_side` | `QuestionSideBySide` | Print one column group per response domain. Check that the headers and cells fit. Results keep row and column keys. |

## Writing, dates and drawings

| Research goal | EDSL type | Python class | What to print |
| --- | --- | --- | --- |
| Collect comments, math work, a code or phone number | `free_text` | `QuestionFreeText` | Use `lines`, `grid`, `boxes` or `phone`. Set `writing_lines` for the height of a grid or the number of writing rows. The reviewed answer is text. |
| Collect an email address | `email` | `QuestionEmail` | Use the default character boxes or `lines`. Check punctuation against the scan. |
| Collect a web address | `url` | `QuestionURL` | Use character boxes or `lines`. Include the scheme. Add writing rows for long addresses. |
| Record a calendar date | `date` | `QuestionDate` | Group digits by year, month and day. Choose `lines` to write the date instead. |
| Record an instant | `date_time` | `QuestionDateTime` | Ask for a date, local time and UTC offset. A time of day alone is insufficient. |
| Collect a sketch or forecast curve | `drawing` | `QuestionDrawing` | Print a frame or coordinate plot. Named curves get separate plots. Review estimated strokes and their order. Locked reference lines need online collection. |
| Collect an ordered list of written items | `list` | `QuestionList` | Write one item per numbered line, up to 20 items. |
| Preserve formatting syntax | `markdown` | `QuestionMarkdown` | **Local only.** Write the Markdown source with its symbols. For a live form, use `free_text`. |
| Correct a passage | `edit` | `QuestionEdit` | Leave space for proofreading marks. Review and save the full revised text. |
| Collect named fields | `dict` | `QuestionDict` | Use a flat record with printable field labels. |
| Fill a fixed extraction template | `extract` | `QuestionExtract` | **Local only.** Print each flat field. Template examples do not become answers. For a live form, use `dict`. |
| Validate a structured record | `pydantic` | `QuestionPydantic` | **Local only.** Use supported flat fields. For a live form, use `dict`. |
| Display instructions within the survey | `survey_message` | `SurveyMessage` | No response mark. A reached message records `continued`. |

## Worked example for a meeting window

Use a bracket for one continuous interval on one day. If someone can attend several separate sessions, use a checkbox matrix. The following example records whole hours from 8 through 20.

```bash
ep surveys create --question-type numerical_range --question-name window --question-text "When can you attend? Use the 24-hour clock." --min-value 8 --max-value 20 --output meeting.ep
ep humanize schema create --survey meeting.ep --paper-layout window=bracket -o meeting.json
ep surveys export-pdf meeting.ep --schema meeting.json -o meeting.pdf
printf '%s\n' '{"window":{"min":9,"max":13}}' > example.json
ep surveys fill-pdf meeting.pdf --answers example.json -o marked.pdf
```

To allow half hours, set `questions.window.paper` to `{"layout":"bracket","min":8,"max":20,"step":0.5}` and regenerate the PDF. Draw both legs to the scale. A single X means equal endpoints. An incomplete bracket goes to review.

## When a requested gesture has no scanner

Clock hands, shaded pie slices, segmented allocation bars, and regions circled on a map are design ideas. The current scanner does not interpret those gestures. For a time of day, consider hours on a bounded numerical scale and state the units. For a labeled floor plan, offer the location names as choices. A drawing can capture strokes, but converting those strokes into a structured time, area or location requires a separate interpretation step. Confirm any change that would alter the research question.

See [layout settings and test copies](design.md), [review and Results](collection.md) and the [Python API](python.md). Check the proof, warnings and online suffix before registering the form. Each printed question must fit its page.
