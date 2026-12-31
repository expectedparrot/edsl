# Show a break between two shuffled sections

Ask about buses and trains in random order. Offer a break after whichever
section comes first. After the second, go straight to the final comment.

Shuffle the two sections as units. Give each its own copy of the break
message. Record which section comes first in a computed answer before
either section starts. Both rules read that same answer.

## Build and save

```python
from edsl import QuestionCompute, QuestionFreeText, Survey, SurveyMessage

first = QuestionCompute(
    question_name="first_section", result_type="text",
    question_text="{{ 'bus' if run.block_positions['travel']['bus'] < run.block_positions['travel']['train'] else 'train' }}",
)
blocks = {}
items = [first]
for service in ("bus", "train"):
    rating = service + "_rating"
    pause = service + "_break"
    items.append(QuestionFreeText(
        question_name=rating, question_text=f"How was your last {service} trip?",
    ))
    items.append(SurveyMessage(
        question_name=pause, question_text="Take a short break before the next section.",
    ))
    blocks[service] = [rating, pause]
items.append(QuestionFreeText(question_name="finish", question_text="Any other comments?"))
survey = Survey(items)
for name in survey.question_names:
    survey.add_question_group(name, name, name + "_page")
survey.randomize_block_order("travel", blocks)
for service in blocks:
    survey.add_skip_rule(service + "_break", "{{ first_section.answer }} != " + repr(service))
survey.git.save("travel.ep", sync_coop=False)
```

## Check both orders

```sh
ep surveys show travel.ep
```

Reopen the survey. Verify the computed answer and each skip rule against
the saved plan. A plan lists both candidate messages. Only one should
survive the rules, immediately after the first rating.

```python
from edsl import Survey
from edsl.surveys.question_plan import block_positions

saved = Survey.git.load("travel.ep", sync_coop=False)
orders = set()
for seed in range(32):
    plan = saved.draw_question_plan(order_seed=seed)
    a, b = plan["block_order"]["travel"]
    orders.add((a, b))
    positions = block_positions(plan["block_order"])
    answer = saved["first_section"].answer_question_directly(
        {"run": {"block_positions": positions}}
    )["answer"]
    assert answer == a
    visible = []
    for name in plan["order"]:
        if name == "first_section":
            continue
        if name.endswith("_break"):
            index = saved.question_names.index(name)
            rule, = saved.rule_collection.applicable_rules(index, before_rule=True)
            if rule.evaluate({"first_section.answer": answer}):
                continue
        visible.append(name)
    assert visible == [a + "_rating", a + "_break", b + "_rating", "finish"]
assert orders == {("bus", "train"), ("train", "bus")}
```

This design requires a full shuffle. A sampled section might have no
position. To ask a follow-up based on an actual answer, keep it with
[its screener](shuffled-follow-ups.md). In a QSF import, `block_precedence`
records when a required slider in the other group is guaranteed to have
a value. A submitted zero counts as an answer.
