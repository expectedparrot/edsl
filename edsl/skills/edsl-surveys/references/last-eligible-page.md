# Save the last eligible page in a shuffled survey

Ask whether a rider used the bus, the train or both. Shuffle the two
follow-up pages. Show only pages for services they used. Save the last
service shown so the next question can refer to it. Leave the code empty
when the rider selected neither service.

Use the same selection for page skips and for the saved value.
`run.block_positions` supplies one-based **planned** positions. A skipped
page still has a position, so only eligible pages can compete. The pair
with position zero supplies the fallback. This assumes that each eligible
page is reached and the survey continues through the computation.

## Build the survey

Save the example in an empty directory.

```python
from edsl import QuestionCheckBox, QuestionCompute, QuestionFreeText, Survey

used = QuestionCheckBox(
    question_name="used", question_text="Which services did you use?",
    question_options=["Bus", "Train"],
)
last = QuestionCompute(
    question_name="last_service", result_type="text",
    question_text="""{{ ([(0, '')]
        + ([(run.block_positions['travel']['road'], 'Bus')]
           if used and used.answer is sequence and 'Bus' in used.answer else [])
        + ([(run.block_positions['travel']['track'], 'Train')]
           if used and used.answer is sequence and 'Train' in used.answer else []))
        | max | last }}""",
)
survey = Survey([
    used,
    QuestionFreeText(question_name="bus", question_text="How was the bus?"),
    QuestionFreeText(question_name="train", question_text="How was the train?"),
    last,
    QuestionFreeText(question_name="more", question_text="What would you change about {{ last_service.answer }}?"),
])
for name in survey.question_names:
    survey.add_question_group(name, name, name + "_page")
survey.randomize_block_order("travel", {"road": ["bus"], "track": ["train"]})
for service in ["Bus", "Train"]:
    survey.add_skip_rule(service.lower(), repr(service) + " not in ({{ used.answer }} or [])")
survey.add_skip_rule("more", "not {{ last_service.answer }}")
survey.git.save("travel.ep", sync_coop=False)
```

## Compare the answer with the visited pages

Reopen the survey. Rehearse each order with both services, with each
service alone and with no selection. Reuse the saved plan on resume.

```python
from edsl import Survey
from edsl.surveys.question_plan import block_positions

saved = Survey.git.load("travel.ep", sync_coop=False)
orders = set()
for seed in range(16):
    plan = saved.draw_question_plan(order_seed=seed)
    orders.add(tuple(plan["block_order"]["travel"]))
    for choices in [[], ["Bus"], ["Train"], ["Bus", "Train"]]:
        answers = {"used.answer": choices}
        seen = []
        for name in plan["order"]:
            index = saved.question_names.index(name)
            if saved.rule_collection.skip_question_before_running(index, answers):
                continue
            if name in ("bus", "train"):
                seen.append(name.title())
            if name == "last_service":
                result = saved[name].answer_question_directly({
                    "used": {"answer": choices},
                    "run": {"block_positions": block_positions(plan["block_order"])},
                })
                answers["last_service.answer"] = result["answer"]
            if name == "more":
                assert choices
        assert sorted(seen) == sorted(choices)
        assert answers["last_service.answer"] == (seen[-1] if seen else "")
assert orders == {("road", "track"), ("track", "road")}
```

For a balanced outer draw (`ep skills show edsl-shared-state --reference references/balanced-section-shuffles.md`),
reserve one section on entry. Gate its pages and eligibility together, and
use the previous code as the fallback for each unassigned section. Check
that an unassigned section leaves the earlier result intact.
