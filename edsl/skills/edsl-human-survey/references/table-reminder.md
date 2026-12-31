# Ask once about missing table cells

Let respondents skip any cell. If anything is missing, ask them once to
check the table and allow them to continue with their current answers.
Keep all columns optional. Add the reminder to the Humanize schema.

```python
from edsl import Survey
from edsl.questions.question_side_by_side import QuestionSideBySide
from edsl.coop.coop_humanize_schema import validate_humanize_schema

table = QuestionSideBySide(
    question_name="trips", question_text="Tell us about your trips.",
    question_items=["Monday", "Tuesday"],
    question_columns=[
        {"key": "mode", "label": "Transport", "kind": "radio", "options": ["Train", "Bus"]},
        {"key": "time", "label": "Waiting time", "kind": "number",
         "fields": [{"key": "min", "label": "Minutes"}]},
    ],
)
survey = Survey([table])
survey.git.save("trips.ep", sync_coop=False)
saved = Survey.git.load("trips.ep", sync_coop=False)
schema = {"questions": {"trips": {"optional": True, "request_response": True}}}
validate_humanize_schema(saved, schema)
```

Pass the schema separately as `humanize_schema` when humanizing the survey.
Preview a blank table, a missing Tuesday answer and both days filled in
with zero minutes of waiting. Only the first two should prompt. A table
with a required column cannot use this whole-table reminder.
