# Shuffle rating pages and follow up only if every score is zero

Ask how many minutes a shopper waited for checkout and pickup. Randomize
the two pages. Ask what worked well only if both waits were zero.
Use a separate answer name for each stop. Put the follow-up after the
entire shuffle so either order works.

```python
from edsl import QuestionFreeText, QuestionNumerical, Survey

stops = ["checkout", "pickup"]
survey = Survey([
    *[QuestionNumerical(question_name=name, min_value=0, max_value=60,
                        question_text=f"How many minutes did you wait for {name}?")
      for name in stops],
    QuestionFreeText(question_name="reason", question_text="What worked well?"),
])
for name in survey.question_names:
    survey.add_question_group(name, name, name + "_page")
# A zero is a real response. A missing wait must fail the test.
tests = [
    f"{{{{ {name}.answer if {name} else 'None' }}}} == 0"
    for name in stops
]
survey.add_skip_rule("reason", "not (" + " and ".join(tests) + ")")
survey.randomize_block_order("waits", {name + "_block": [name] for name in stops})
survey.git.save("waits.ep", sync_coop=False)
```

Run `ep surveys show waits.ep`. Verify both waits appear in the rule and
the reason stays outside the two moving blocks. Reopen the survey and
check which pages a respondent actually sees.

```python
from edsl import Survey

survey = Survey.git.load("waits.ep", sync_coop=False)
orders = {tuple(survey.draw_question_plan(order_seed=i)["order"]) for i in range(24)}
assert orders == {("checkout", "pickup", "reason"), ("pickup", "checkout", "reason")}
for order in orders:
    for first, second, follow in [(0, 0, True), (0, 3, False), (4, 0, False)]:
        answers = {}
        page = survey.next_group(answers=answers, order=list(order))
        for name, wait in zip(order[:2], (first, second)):
            assert page["question_names"] == [name]
            answers[name + ".answer"] = wait
            page = survey.next_group(page["group_name"], answers, order=list(order))
        assert page["is_end"] == (not follow)
        if follow:
            assert page["question_names"] == ["reason"]
rule, = [r for r in survey.rule_collection if r.before_rule]
assert rule.evaluate({"checkout.answer": 0})
assert rule.evaluate({"pickup.answer": 0, "checkout.answer": None})
```

For an imported Loop & Merge block, inspect `data.loop_rows` for the
source IDs. This example needs every row. If only a subset is shown,
first decide whether the rule should cover all candidates or only
the rows each respondent saw.
