# Pick one block and save its code after the questions

To randomly assign a block and set embedded data, save one draw and reuse it to select the questions and the field values. This example shows how to assign one block and save a treatment code even when the write comes after the questions.

For customers with more than ten visits, show either a pickup or a delivery
question with equal probability. Record the channel after the question.
Keep the original channel when neither question applies.

If everyone receives a treatment, omit the visit counter and its skip rules.
Keep one draw and one arm code per person. If no field needs to be saved,
route on the draw directly, omit the channel write and remove the channel
reference in the closing question.

## Build from a survey brief

Use a numeric scenario value for visits and a text column for the incoming
channel. One uniform draw determines the question and the saved channel.
For balance across customers, use a shared reservation. Run `ep skills show edsl-shared-state --reference references/balanced-arms.md`.

```python
from edsl import QuestionCompute, QuestionFreeText, QuestionRandom, Survey

survey = Survey([
    QuestionCompute(question_name="count_visits", question_text="{{ scenario.visits }}"),
    QuestionRandom(question_name="draw"),
    QuestionCompute(question_name="arm", result_type="text",
                    question_text="{{ 'pickup' if draw.answer < 0.5 else 'delivery' }}"),
    QuestionFreeText(question_name="pickup", question_text="How was pickup?"),
    QuestionFreeText(question_name="delivery", question_text="How was delivery?"),
    QuestionCompute(question_name="channel", result_type="text",
                    question_text="{{ arm.answer if arm is defined and arm.answer else scenario.original }}"),
    QuestionFreeText(question_name="comment", question_text="Any comments on {{ channel.answer }}?"),
])
for name in ("draw", "arm", "pickup", "delivery"):
    survey.add_skip_rule(name, "{{ count_visits.answer }} <= 10")
for name in ("pickup", "delivery"):
    survey.add_skip_rule(name, "{{ arm.answer if arm else '' }} != " + repr(name))
survey.git.save("channels.ep", sync_coop=False)
```

## Check both alternatives and a skipped customer

Run `ep surveys show channels.ep`. Reopen the saved file. Check both sides
of the draw boundary, the exact threshold and a fractional count above it.

```python
from edsl import Survey

survey = Survey.git.load("channels.ep", sync_coop=False)
for visits, value, expected in [(10, None, "store"), (11, 0.49, "pickup"), (10.5, 0.5, "delivery")]:
    context = {"scenario": {"visits": visits, "original": "store"}}
    answers = {}
    shown = []
    for i, name in enumerate(survey.question_names):
        if survey.rule_collection.skip_question_before_running(i, answers):
            continue
        if name == "draw":
            assert value is not None
            context[name] = {"answer": value}
        elif name in ("pickup", "delivery", "comment"):
            shown.append(name)
            continue
        else:
            context[name] = survey[name].answer_question_directly(context)
        answers[name + ".answer"] = context[name]["answer"]
    assert shown == (["comment"] if value is None else [expected, "comment"])
    assert answers["channel.answer"] == expected
```

For a QSF, check `data.numeric_recipient_inputs` for required numeric columns.
Supply finite numbers. A missing or null value stays blank. An invalid value
such as a Boolean or numeric string ends the attempt at the reader. Look in
`data.uniform_block_assignments` for the random question (`draw`), selected
index (`question`), arm membership and field readers. A trailing write
(`fields_after_blocks`) cannot be used by a prompt inside its own block.
An unassigned recipient declaration preserves the incoming scenario value.

## Check a balanced draw

Use `data.allocations` for a balanced group. Match the chosen index to both
its page list and its `fields` mapping. A root declaration can include an
initial code alongside visitor inputs. Try an initial code of `00` and two
groups that set `01` and `02`. An eligible person sees one group. A skipped
person keeps `00` and consumes no reservation. With `fields_after_blocks`
enabled, the group sees `00` and the follow-up sees the chosen code. Reload
each page and check that the shared count changes only once per eligible
person.

Use the exact labels from `data.recipient_inputs` as scenario keys. A
recipient column named `condition = 1` is read with
`scenario["condition = 1"]`. If the brief calls for setting `condition`,
save the assigned code explicitly. Keep codes with leading zeros as text.
