# Sample pages and follow up if a repeated message was shown

Draw one of three pages. The first two show the same notice and the
third asks for a comment. Ask whether the notice was clear only if a
respondent actually advanced past a copy. Always finish with a feedback
question. Each page has an equal chance, so two thirds of draws show
the notice in expectation.

## Create the three alternatives

Use a distinct name per visit. Each `SurveyMessage` records `continued`
when served. Place the follow-up outside the sample, after all possible
visits. For the opposite condition, use the same skip expression without
the outer `not`.

```python
from edsl import QuestionFreeText, Survey, SurveyMessage

copies = ["notice_a", "notice_b"]
survey = Survey([
    *[SurveyMessage(question_name=name, question_text="The library closes at 6 pm.")
      for name in copies],
    QuestionFreeText(question_name="comment", question_text="How often do you visit?"),
    QuestionFreeText(question_name="clarity", question_text="Was the notice clear?"),
    QuestionFreeText(question_name="finish", question_text="Any other feedback?"),
])
for name in survey.question_names:
    survey.add_question_group(name, name, name + "_page")
seen = " or ".join("{{ " + name + ".answer if " + name + " else 'None' }} == 'continued'"
                   for name in copies)
survey.add_skip_rule("clarity", "not (" + seen + ")")
survey.randomize_block_order(
    "pages", {name + "_arm": [name] for name in [*copies, "comment"]}, sample_size=1
)
survey.git.save("notice.ep", sync_coop=False)
```

## Check all three paths after saving

Run `ep surveys show notice.ep` and inspect the sample size and the
two answer names in the skip rule. Reopen the file to test actual pages.

```python
from edsl import Survey

survey = Survey.git.load("notice.ep", sync_coop=False)
paths = set()
for seed in range(48):
    plan = survey.draw_question_plan(sampling_seed=seed, order_seed=seed)
    route = {"order": plan["order"], "unselected": plan["unselected"]}
    answers = {}
    page = survey.next_group(answers=answers, **route)
    while not page["is_end"]:
        name, = page["question_names"]
        assert name not in answers
        answers[name] = "continued" if name.startswith("notice_") else "fine"
        page = survey.next_group(page["group_name"], answers, **route)
    paths.add(tuple(answers))
assert paths == {
    ("notice_a", "clarity", "finish"),
    ("notice_b", "clarity", "finish"),
    ("comment", "finish"),
}
```

A planned draw alone cannot prove exposure. For imported QSFs, check
the source question ID against every visit in the report. Keep a
follow-up under review if another copy can shuffle after it. A blank
answer on a regular question does not establish that it was skipped.
