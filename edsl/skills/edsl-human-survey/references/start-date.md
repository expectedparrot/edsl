# Route by the day a respondent starts

Ask a Friday question only if the interview began on Friday in New York.
Show everyone the closing question. Resuming on Saturday must keep the
original decision.

Use `survey.start_date` in the Humanize settings. Coopr derives this
scenario value from the original attempt. Set the study's IANA time zone
explicitly. For model interviews, attach a scenario with the same field
and an explicit simulated value. Run this example in an empty directory.

```python
from datetime import datetime, timezone
from edsl import QuestionCompute, QuestionFreeText, Scenario, Survey
from edsl.coop.start_date import StartDate
from edsl.coop.coop_humanize_schema import validate_humanize_schema

clock = StartDate(field="local_day", time_zone="America/New_York", format="weekday")
schema = {"survey": {"start_date": clock.model_dump()}}
survey = Survey([
    QuestionCompute(question_name="day", question_text="{{ scenario.local_day }}", result_type="text"),
    QuestionFreeText(question_name="friday", question_text="What went well this week?"),
    QuestionFreeText(question_name="closing", question_text="What should we change?"),
])
survey.add_skip_rule("friday", "{{ day.answer }} != 'Friday'")
survey.git.save("weekly.ep", sync_coop=False)
saved = Survey.git.load("weekly.ep", sync_coop=False)
validate_humanize_schema(saved, schema)

for hour, expected in [(4, "Friday"), (5, "Saturday")]:
    stamp = datetime(2026, 1, 3, hour, tzinfo=timezone.utc)
    row = Scenario({clock.field: clock.value_at(stamp)})
    assert row["local_day"] == expected
    value = saved["day"].answer_question_directly({"scenario": row})["answer"]
    destination = saved.next_question("day", {"day": value})
    assert destination.question_name == ("friday" if expected == "Friday" else "closing")
```

Pass the separate schema as `humanize_schema` when deploying. Check a
fresh attempt on each side of local midnight and resume the first one
after midnight. The first participant should keep the Friday path.
Use `format="iso"` for a date such as `2026-01-02` or
`format="weekday_month_day"` for `Friday, January 2`.

For QSF import use `ep surveys import-qsf study.qsf --time-zone America/New_York --output study.ep`.
Inspect `data.start_date` before deployment. The importer recognizes a
single English `${date://CurrentDate/DM}` assignment at entry. The date
of a later question could differ. Leave those uses under review. Check
the original account zone with the survey owner. The CLI defaults to UTC.
