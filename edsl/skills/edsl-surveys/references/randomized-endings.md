# Shuffle a stop with two optional sections

Ask for an initial comment. Put two optional prompts and a hidden stop
in random order. End the interview at the stop, even if it comes first
in the shuffle. Respondents see zero, one or two optional prompts with
equal probability. Each prompt individually has a one-half chance of
appearing because it can fall on either side of the stop.

Use a compute question on its own page for the stop. Move it as one of
three blocks. Put the stop rule on the marker itself. The plan records
the whole permutation, including any prompts after the stop.

```python
from edsl import QuestionCompute, QuestionFreeText, Survey

survey = Survey([
    QuestionFreeText(question_name="intro", question_text="How was your visit?"),
    QuestionFreeText(question_name="food", question_text="How was the food?"),
    QuestionFreeText(question_name="service", question_text="How was the service?"),
    QuestionCompute(question_name="finish", question_text="end", result_type="text"),
])
for name in survey.question_names:
    survey.add_question_group(name, name, name + "_page")
survey.add_stop_rule("finish", "{{ finish.answer }} == 'end'")
survey.randomize_block_order("optional", {
    "meal": ["food"], "staff": ["service"], "exit": ["finish"],
})
survey.git.save("optional.ep", sync_coop=False)
```

Run `ep surveys show optional.ep`. Check that the stop has its own block,
the order has no sample size and the rule ends the survey after the marker.
Reopen the file and compare exposure with the plan for all six permutations.

```python
from edsl import Survey

survey = Survey.git.load("optional.ep", sync_coop=False)
seen = set()
for seed in range(64):
    order = survey.draw_question_plan(order_seed=seed)["order"]
    seen.add(tuple(order))
    answers = {}
    page = survey.next_group(answers=answers, order=order)
    served = []
    while not page["is_end"]:
        name, = page["question_names"]
        if name == "finish":
            answers["finish.answer"] = survey[name].answer_question_directly({})["answer"]
        else:
            served.append(name)
        page = survey.next_group(page["group_name"], answers, order=order)
    assert served == order[:order.index("finish")]
assert len(seen) == 6
```

## Choose exactly one ending

If everyone should reach one of several endings after the final question,
use a pick-one draw instead. Give each alternative its own compute marker
and skip it unless the draw selected that alternative. For balanced
assignment use a shared allocator and a stable respondent ID. With nested
choices, reserve the inner assignment only on entry to the selected arm.
Check for one submitted marker per completed interview. A skipped marker
can appear in stored responses with an empty answer.

For a QSF import, inspect `flow_endings` in the report and compare the
marker names with the Humanize completion settings. Check destination
URLs separately before deployment. A stop can work even if a link to
an external service needs configuration.
