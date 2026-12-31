# Shuffle repeated pages and reveal a follow-up on the same page

Ask about tea and coffee in random order. Show one drink per page.
Reveal the reason immediately when a shopper chooses Yes for that drink.
Changing the answer to No should hide the reason again.

Build one group per drink. Give each drink separate answer names, even
if the wording repeats. The block order moves both questions together.
The Humanize condition reacts to edits in the form. Derive the EDSL skip
rule from that same condition for sequential interviews.

```python
import json
from pathlib import Path
from edsl import QuestionFreeText, QuestionMultipleChoice, Survey
from edsl.coop.coop_humanize_schema import validate_humanize_schema
from edsl.surveys.in_page_conditions import ChoiceSelected, choice_skip_expression

questions, blocks, conditions = [], {}, {}
for drink in ("tea", "coffee"):
    tried, reason = drink + "_tried", drink + "_reason"
    blocks[drink] = [tried, reason]
    questions.extend([
        QuestionMultipleChoice(question_name=tried,
                               question_text=f"Did you try the {drink}?",
                               question_options=["Yes", "No"]),
        QuestionFreeText(question_name=reason,
                         question_text=f"Why did you try the {drink}?"),
    ])
    conditions[reason] = ChoiceSelected(source=tried, option="Yes")

survey = Survey(questions)
for drink, (tried, reason) in blocks.items():
    survey.add_question_group(tried, reason, drink + "_page")
    survey.add_skip_rule(reason, choice_skip_expression(conditions[reason], survey))
survey = survey.randomize_block_order("drinks", blocks)
schema = {"survey": {
    "presentation": "group",
    "in_page_conditions": {k: v.model_dump() for k, v in conditions.items()},
}}
survey.git.save("drinks.ep", sync_coop=False)
Path("drinks.json").write_text(json.dumps(schema))
saved = Survey.git.load("drinks.ep", sync_coop=False)
settings = json.loads(Path("drinks.json").read_text())
validate_humanize_schema(saved, settings)

orders = {tuple(saved.draw_question_plan(order_seed=i)["order"]) for i in range(24)}
assert orders == {
    (*blocks["tea"], *blocks["coffee"]),
    (*blocks["coffee"], *blocks["tea"]),
}
for drink, (tried, reason) in blocks.items():
    rule, = [r for r in saved.rule_collection if r.before_rule
             and r.current_q == saved.question_name_to_index[reason]]
    other = "coffee" if drink == "tea" else "tea"
    for choice, skip in [("No", True), ("Yes", False), ("No", True)]:
        assert rule.evaluate({
            tried + ".answer": choice,
            other + "_tried.answer": "Yes" if skip else "No",
        }) == skip
```

Use `ep surveys show drinks.ep` to inspect the groups and rules. Supply
the separate `drinks.json` settings when humanizing the survey. Preview
each page and switch Yes to No before clicking Next.

For a QSF import, compare `data.loop_rows` and `data.in_page_sources`
with the saved report. A current-row predicate uses the original row
ID, even when another row comes first. If the same block is visited twice,
check the flow ID as well. For a follow-up on a separate page, see
[submitted follow-ups](shuffled-follow-ups.md).
