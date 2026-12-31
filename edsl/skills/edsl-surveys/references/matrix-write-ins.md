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


## Repeat the submitted name in a later grid

Give each follow-up a fixed key so that two services with the same name
can receive different ratings. Keep a reference row visible. Include
the other service only when its name was entered, even if the respondent
rated Other on the first page. Run this after saving `services.ep` above.

```python
from edsl import QuestionMatrix, Survey

survey = Survey.git.load("services.ep", sync_coop=False)
follow = QuestionMatrix(
    question_name="recommend",
    question_text="Would you recommend these services?",
    question_items=(
        "{{ ['pickup', 'extra'] if other_name is defined and other_name.answer is string "
        "and other_name.answer != '' else ['pickup'] }}"
    ),
    item_labels={
        "pickup": "Pickup",
        "extra": "{{ (other_name.answer if other_name is defined and other_name.answer is string else '') | verbatim }}",
    },
    question_options=["Yes", "No"],
)
survey.add_question(follow)
survey.add_question_group("recommend", "recommend", "recommendations")
saved = Survey.from_dict(survey.to_dict())
for name in ("Pickup", "{{ raw }}", "", None):
    grid = saved["recommend"].render({"other_name": {"answer": name}})
    expected = {"pickup": "Pickup"}
    if name:
        expected["extra"] = name
    assert grid.item_labels == expected
    assert grid.question_items == list(expected)
```

For a QSF, compare `ChoiceTextEntryValue/8` with the free-text question
mapped to source row 8 in `data.matrix_row_inputs`. A cell test such as
`SelectableChoice/8/1` checks the rating independently. Use separate
pages so both answers are available before evaluating the follow-up.

## Collect an explanation beside a budget amount

A budget uses its option keys. Give the write-in its own question on the
same page and use the option key even when its displayed label changes.

```python
from edsl import QuestionBudget, QuestionFreeText, Survey
from edsl.coop.coop_humanize_schema import validate_humanize_schema

expenses = Survey([
    QuestionBudget(question_name="spending", question_text="Allocate 100 points.",
                   question_options=["travel", "other"], budget_sum=100,
                   option_labels={"travel": "Travel", "other": "Other expense"}),
    QuestionFreeText(question_name="detail", question_text="Which other expense?"),
])
expenses.add_question_group("spending", "detail", "allocation")
settings = {
    "survey": {"presentation": "group"},
    "questions": {
        "spending": {"row_text_questions": {"other": "detail"}},
        "detail": {"optional": True},
    },
}
validate_humanize_schema(expenses, settings)
assert expenses["spending"].create_response_model()(answer=[60, 40]).answer == [60, 40]
```

Preview the page. Enter 60 for Travel and 40 for Other expense, then type
a description. Check that the total remains 100. For QSF imports,
`data.budget_row_inputs` maps source choice IDs to the free-text answers.
