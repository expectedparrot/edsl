# Skip the rest of a block before shuffled sections

Ask whether the rider has used public transit. For a first-time rider,
skip both trip questions and start whichever section the rider drew first.
Ask everyone about fares and safety, in either order.

## Build the survey

Put a before-rule on each remaining question in the opening block.
A jump straight to fares could bypass safety when safety comes first.

```python
from edsl import QuestionFreeText, QuestionMultipleChoice, Survey

survey = Survey([
    QuestionMultipleChoice(question_name="first", question_text="Is this your first ride?",
                           question_options=["Yes", "No"]),
    QuestionFreeText(question_name="route", question_text="What route did you take last time?"),
    QuestionFreeText(question_name="trip", question_text="How long did it take?"),
    QuestionFreeText(question_name="fares", question_text="What would be a fair price?"),
    QuestionFreeText(question_name="safety", question_text="What would make you feel safe?"),
])
for name in survey.question_names:
    survey.add_question_group(name, name, name + "_page")
for name in ("route", "trip"):
    survey.add_skip_rule(name, "{{ first.answer }} == 'Yes'")
survey.randomize_block_order("topics", {"price": ["fares"], "security": ["safety"]})
survey.git.save("rides.ep", sync_coop=False)
```

## Verify all four paths

Run `ep surveys show rides.ep`. Check both skip rules and the two blocks.
Reopen the survey and compare each actual page sequence with the draw.

```python
from edsl import Survey

survey = Survey.git.load("rides.ep", sync_coop=False)
orders = set()
for seed in range(20):
    order = survey.draw_question_plan(order_seed=seed)["order"]
    topics = tuple(order[-2:])
    orders.add(topics)
    for answer, details in [("Yes", []), ("No", ["route", "trip"])]:
        answers = {}
        page = survey.next_group(answers=answers, order=order)
        while not page["is_end"]:
            name, = page["question_names"]
            assert name not in answers
            answers[name] = answer if name == "first" else "ok"
            page = survey.next_group(page["group_name"], answers, order=order)
        assert list(answers) == ["first", *details, *topics]
assert orders == {("fares", "safety"), ("safety", "fares")}
```

If the exit depends on seeing a confirmation page, test for the saved
`continued` value of its `SurveyMessage`. A hidden confirmation must leave
the retry available. See [message exposure](message-exposure.md). With
sampling, pass both `order` and `unselected` from the same draw when testing.
