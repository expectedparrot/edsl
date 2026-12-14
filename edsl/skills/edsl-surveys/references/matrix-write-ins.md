# Shuffle rating rows with a write-in beside Other

Ask shoppers to rate two services and an optional Other service. Keep
the write-in attached to Other as the rows move. On the next page ask
what would improve that service only if the shopper supplied its name.

Save the survey and Humanize settings together in an empty directory.

```python
import json
from pathlib import Path
from edsl import QuestionFreeText, QuestionMatrix, Survey

survey = Survey([
    QuestionMatrix(question_name="service", question_text="Rate each service you used.",
                   question_items=["Pickup", "Delivery", "Other"],
                   question_options=["Good", "Poor"], randomize_items=True,
                   allow_partial=True),
    QuestionFreeText(question_name="other_name", question_text="Which other service?"),
    QuestionFreeText(question_name="improve", question_text="What would improve it?"),
])
survey.add_question_group("service", "other_name", "ratings")
survey.add_question_group("improve", "improve", "detail")
survey.add_skip_rule("improve", "{{ other_name.answer if other_name else 'None' }} in [None, '']")
settings = {
    "survey": {"presentation": "group"},
    "questions": {
        "service": {"optional": True, "row_text_questions": {"Other": "other_name"}},
        "other_name": {"optional": True},
    },
}
survey.git.save("services.ep", sync_coop=False)
Path("services.json").write_text(json.dumps(settings))
```

Reopen both files. Check that omitting the name skips the detail page and
that changing the rating alone leaves that decision unchanged.

```python
import json
from pathlib import Path
from edsl import Survey
from edsl.coop.coop_humanize_schema import validate_humanize_schema

saved = Survey.git.load("services.ep", sync_coop=False)
settings = json.loads(Path("services.json").read_text())
validate_humanize_schema(saved, settings)
rule, = [r for r in saved.rule_collection if r.before_rule]
for rating in ({}, {"Other": "Poor"}):
    for text, skip in [("", True), ("Repairs", False), (None, True)]:
        answers = {"service.answer": rating, "other_name.answer": text}
        assert rule.evaluate(answers) == skip
```

Use the settings when humanizing. In a web preview, check both the table
and the narrow stacked layout. The rating lives in `service.answer` and
the name in `other_name.answer`. A sequential interview asks the free-text
question separately. A `checkbox_matrix` uses the same row mapping.

For an imported QSF, inspect `data.matrix_row_inputs`. Each entry maps
source row IDs to the text answers. The Humanize schema maps the grid's
actual row keys to those same names. A branch should read the text
answer for the intended ID even after a shuffle.
