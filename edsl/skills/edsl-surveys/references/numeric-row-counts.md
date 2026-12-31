# Shuffle ratings and count matching rows for a follow-up

Ask everyone to rate food, service and price in a random order. Count how
many ratings equal five. If at least two match, ask what went well.

Keep each rating's name fixed. Put the count after the whole shuffled page.
Count equalities instead of adding the ratings. A missing answer contributes
zero matches. A submitted zero is still an answer.

## Build and reopen the survey

```python
from edsl import QuestionCompute, QuestionFreeText, QuestionNumerical, Survey

names = ["food", "service", "price"]
ratings = [
    QuestionNumerical(question_name=name, min_value=0, max_value=5,
                      question_text=f"Rate the {name} from 0 to 5.")
    for name in names
]
terms = [f"1 if {name} is defined and {name}.answer == 5 else 0" for name in names]
count = QuestionCompute(question_name="top_ratings",
                        question_text="{{ [" + ", ".join(terms) + "] | sum }}")
comment = QuestionFreeText(question_name="praise", question_text="What went well?")
survey = Survey([*ratings, count, comment])
survey.add_question_group("food", "price", "ratings")
survey.randomize_question_order("items", names, fixed_page_slots=True)
survey.add_skip_rule("praise", "{{ top_ratings.answer }} < 2")
survey.git.save("ratings.ep", sync_coop=False)

saved = Survey.git.load("ratings.ep", sync_coop=False)
orders = {tuple(saved.draw_question_plan(order_seed=i)["order"]) for i in range(64)}
assert len(orders) == 6
assert all(order[-2:] == ("top_ratings", "praise") for order in orders)
rule, = saved.rule_collection.applicable_rules(4, before_rule=True)
for answers, expected in [({}, 0), ({"food": 5, "price": 0}, 1),
                          ({"service": 5, "price": 5}, 2), (dict.fromkeys(names, 5), 3)]:
    context = {key: {"answer": value} for key, value in answers.items()}
    score = saved["top_ratings"].answer_question_directly(context)["answer"]
    assert score == expected
    assert bool(rule.evaluate({"top_ratings.answer": score})) == (expected < 2)
```

## Check an import

For a QSF, look at `data.numeric_row_counts` in `ep surveys import-qsf`.
Each entry lists the original counter, its earlier answer and every check.
Match each `qid` and `row` with the saved `question` and expected `value`.
The importer can combine a group of increments if each branch only adds one
to the same counter and nothing can read an intermediate result. Check
the final total against the latest counter values before deploying.

A running total of durations needs a different calculation. See
[numeric input rows](numeric-rows.md).
