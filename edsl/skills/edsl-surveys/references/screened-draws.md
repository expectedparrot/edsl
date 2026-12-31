# Screen respondents before drawing a random arm

Ask whether the shopper visited today. Only visitors get a randomly
assigned question about price or service. Everyone rates the location.
Shuffle the location section with the section containing the draw.
End with a comment box.

## Build from the brief

All alternatives share one entry condition. Put that condition on the
draw itself. Keep the draw and both alternatives in one block so the
location question can move before or after the whole section. Use the
same stored draw for every question in the chosen arm.

```python
from edsl import QuestionFreeText, QuestionMultipleChoice, QuestionRandom, Survey

survey = Survey([
    QuestionMultipleChoice(question_name="visited", question_text="Did you visit today?",
                           question_options=["Yes", "No"]),
    QuestionRandom(question_name="ticket"),
    QuestionFreeText(question_name="price", question_text="How were the prices?"),
    QuestionFreeText(question_name="service", question_text="How was the service?"),
    QuestionFreeText(question_name="location", question_text="How convenient is the location?"),
    QuestionFreeText(question_name="comment", question_text="Any other comments?"),
])
survey.add_skip_rule("ticket", "{{ visited.answer }} != 'Yes'")
survey.add_skip_rule("price", "{{ ticket.answer if ticket else -1 }} < 0 or {{ ticket.answer if ticket else -1 }} >= 0.5")
survey.add_skip_rule("service", "{{ ticket.answer if ticket else -1 }} < 0.5")
for name in survey.question_names:
    survey.add_question_group(name, name, "page_" + name)
survey.randomize_block_order("sections", {
    "visit": ["ticket", "price", "service"], "access": ["location"],
})
survey.git.save("shopping.ep", sync_coop=False)
```

## Rehearse both orders

Run `ep surveys show shopping.ep`. Then reopen the package and test both
sides of the midpoint. The draw itself must be absent for nonvisitors.

```python
from edsl import Survey

survey = Survey.git.load("shopping.ep", sync_coop=False)
for value, arm in [(None, None), (0, "price"), (0.499, "price"), (0.5, "service")]:
    answers = {"visited": "No" if arm is None else "Yes"}
    if arm:
        answers["ticket"] = value
    paths = set()
    for seed in range(12):
        order = survey.draw_question_plan(order_seed=seed)["order"]
        page = survey.next_group(order=order)
        route = []
        while not page["is_end"]:
            assert page["group_name"] and len(route) < len(order)
            route.extend(page["question_names"])
            page = survey.next_group(page["group_name"], answers, order=order)
        paths.add(tuple(route))
    visit = ("ticket", arm) if arm else ()
    assert paths == {
        ("visited", *visit, "location", "comment"),
        ("visited", "location", *visit, "comment"),
    }
```

For different eligibility rules on each alternative, determine the eligible
set before sampling. For balanced draws among eligible alternatives (`ep skills show edsl-shared-state --reference references/eligible-randomizers.md`)
use a shared allocator. If a screen controls just one page inside an
already assigned arm, use [conditional page shuffles](conditional-arm-shuffles.md).
