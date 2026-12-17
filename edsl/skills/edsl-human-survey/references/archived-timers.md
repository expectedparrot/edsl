# Restore a timer from a QSF archive

Run `ep surveys import-qsf study.qsf --include-archived-questions --output study.ep`.
Open the JSON report at `data.report.path`. Under `archived_questions`, look
in `timer_templates` for deleted controls and `unplaced_timer_templates` for
definitions without a block. Both maps use the original question ID. An
unused block with a known page has its own survey in `timed_blocks`.

A template has no active page. Choose the new prompts and keep the new
survey separate from the live import. If the template has no condition,
you can also call `bind_timer_to_group(template, "reading")` for an existing
group. Add that result to the group's Humanize page timers and validate
the schema against the destination survey.

## Time a reading page only for the assigned visitors

This example uses a sample template. Replace it with the full entry from
the report. An embedded field comparison reads the original text field
from the scenario. Include it in every row of the ScenarioList.

```python
import json
from pathlib import Path
from edsl import QuestionFreeText, ScenarioList, Scenario, Survey
from edsl.interop.qsf import restore_timer_page

template = {
    "key": "qsf_QID18",
    "source": {"qid": "QID18", "export_tag": "ReadTime",
               "choice_ids": {"page_submit": "3"}},
    "metrics": ["page_submit"], "min_seconds": 10,
    "auto_advance_seconds": None, "show_timer": False,
    "display_condition": {"field": "version", "operator": "EqualTo", "value": "long"},
}
prompts = [QuestionFreeText(question_name="summary", question_text="Summarize the passage.")]
survey, schema = restore_timer_page(template, prompts, group="reading")
survey.git.save("reading.ep", sync_coop=False)
Path("reading.json").write_text(json.dumps(schema))
saved = Survey.git.load("reading.ep", sync_coop=False)
rows = ScenarioList([Scenario({"version": value}) for value in ["long", "short"]])
for row in rows:
    page = saved.next_group("timer_input", {"timer_field": row["version"]})
    assert page["is_end"] == (row["version"] == "short")
    if not page["is_end"]:
        assert page["group_name"] == "reading" and page["question_names"] == ["summary"]
```

The local check supplies the computed field answer directly. For a human
preview, use the saved survey with its JSON schema and test each scenario.
Only the long version should open a timed page. Check the minimum wait and
the recorded Page Submit metric. Do not infer a former page from a timer ID.

For an unused notice that repeats submitted choices, open the archived
timed block. Its `prior_answers` record identifies the earlier source
block and question IDs. Submit different labels for each input and
compare the rendered recap with the submitted values. When the block
has `country_name_checks`, test true, false and unknown in the named
scenario field. Only a visible notice page records its clock.

For a live retry page, open the timer whenever at least one retry
appears. EDSL can check that the timer condition is the union of the
item conditions. If one item needs two consecutive misses, keep that
pair together. Test no misses, each single miss and all misses.

For a restored quiz timer, look for `display_condition.any_of`. Each
inner list contains tests that must all hold. Any matching list enables
the timed page. Pass `controller` as a dictionary mapping the original
QIDs to required `QuestionMultipleChoice` objects with matching labels.
A test with `requires` is a retry. It appears only when the named
earlier test holds. Try a correct first answer, a successful retry and
two misses. Confirm the original timer metrics retain their source IDs.
A hidden page timer has no options for the respondent to shuffle.

For a choice test, read `display_condition.qid` and identify the original
multiple-choice question. Pass that question as `controller=` to
`restore_timer_page`. It becomes the first page. Check each option against
the stored choice ID and the Selected or NotSelected operator. Stop if the
locator, response labels or placement are ambiguous.

## Check a timed page that reads an earlier answer

Inspect `data.archived_timer_inputs` in the CLI output. Match the timer
QID and block ID to the entry under `archived_questions.timed_blocks`.

When an entry has `choice_history`, the archived survey starts with no
earlier visits. To restore a later visit, call
`edsl.interop.qsf.with_choice_history(package, displayed={"QID1"}, selected={})`
for a respondent who saw QID1 and left it blank. Use an empty set for a
skipped prompt. Test a selection with `selected={"QID1": ["2"]}` and
include QID1 in `displayed`. Keep the returned scenario with that visit.
Check each order, refresh the same draw and verify which page receives
the timer when its slot moves. The original live survey is unchanged.

The `prior_answers` record identifies the inactive source block and its
required choices. The importer inserts a separate input page for reuse
and leaves the live flow alone. This page is a reconstruction. The export
does not specify where the unused blocks once appeared.

When `draw_flow_id` is present, keep the accompanying ScenarioList and
allocation method. Try every assignment and each choice, then change the
answer and revisit the timed page. Only the visible choice should affect
the follow-up. Verify that the timer starts after the input page.
Ambiguous placements, optional inputs and draws that do not match the
choice conditions still need review.

## Check conditional second visits

For each entry in `data.archived_timer_inactive_choices`, find the block
in `archived_questions.timed_blocks` and compare `choice_id` with the
original menu for `qid`. The removed option cannot show `display_qid`.
Try every remaining answer. When none of the second group's prompts
match, Coopr should skip that group without starting its clock.

## Check clock settings

Review `data.timer_visibility_defaults` and `data.archived_timer_visibility_defaults`.
Check `data.archived_flash_objects` before restoring unused timed blocks.
An inert notice occupies the display's position. Match its library ID,
size and quality to the archive and replace the activity before launch.
The automatic deadline and manual Next minimum are independent. If the
deadline is earlier, test that the deadline advances the page while Next
is still disabled. Check the visit reason and the recorded duration.

For legacy I or D timers that omit ShowTimer, EDSL assumes the clock is hidden.
Verify that assumption against the original preview. Seconds alone never sets a deadline.

For each QID in `data.archived_timer_clocks`, check the original instructions
before restoring the template. Supply `clock_direction="up"` to
`restore_timer_page` or `bind_timer_to_group` for elapsed time.
Use `clock_direction="down"` only for a countdown starting at zero.
Leave the template archived when the intended behavior is unknown.

On a page with multiple timers, test Next just before and at the longest
minimum. Check each source QID in the export and test any automatic
deadline separately.
