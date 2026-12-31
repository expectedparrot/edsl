# Shuffle sections and the questions inside each section

Everyone rates food, drinks and service. Vary the order of the sections
and the two questions within each one. Keep the pair together and leave
the closing comment last.

Give each section a block in the outer order. Within each section, give
each question a block in its own inner order. Leave out `sample_size`
at both levels so all six ratings appear. A single shuffle of six
questions can split the pairs. These independent shuffles do not
guarantee equal position counts across respondents.

## Build and check the saved survey

Run this example in a fresh directory. In the CLI, the equivalent is one
`ep surveys set-block-order` for the sections and one per section for
the items. Omit `--sample-size` each time.

```python
from edsl import QuestionFreeText, Survey

sections = {"food": ["soup", "salad"], "drinks": ["tea", "coffee"],
            "service": ["greeting", "checkout"]}
ratings = [
    QuestionFreeText(question_name=name, question_text=f"How was the {name}?")
    for pair in sections.values() for name in pair
]
finish = QuestionFreeText(question_name="finish", question_text="Any other comments?")
survey = Survey([*ratings, finish])
survey.randomize_block_order("sections", sections)
for section, pair in sections.items():
    survey.randomize_block_order(f"{section}_items", {name: [name] for name in pair})
survey.git.save("ratings.ep", sync_coop=False)

saved = Survey.git.load("ratings.ep", sync_coop=False)
orders = set()
for seed in range(512):
    plan = saved.draw_question_plan(order_seed=seed)
    draws = plan["block_order"]
    assert sorted(draws["sections"]) == sorted(sections)
    expected = []
    for section in draws["sections"]:
        pair = draws[f"{section}_items"]
        assert sorted(pair) == sorted(sections[section])
        expected.extend(pair)
    assert plan["order"] == expected + ["finish"]
    orders.add(tuple(expected))
assert len(orders) == 48
```

There are six section orders and two orders per pair, giving
6 × 2 × 2 × 2 = 48 possible plans. The rehearsal checks coverage and
adjacency. It does not test whether every plan occurs equally often.

Run `ep surveys show ratings.ep`. Under `data.block_order_parents`,
check that each inner order points to its own block in `sections`.
If you add routing rules, compare the plan with actual exposure in
`randomization.exposure_order`.

For a subset at either level, see [nested samples](nested-randomizers.md).
For balanced assignment of topics across respondents followed by a full
shuffle, run `ep skills show edsl-shared-state --reference references/balanced-section-shuffles.md`.
