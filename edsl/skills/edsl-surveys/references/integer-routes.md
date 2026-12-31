# Draw a random integer and route people to shuffled blocks

Send three quarters of visitors to two questions about the café and
one quarter to two questions about the park. Shuffle the two questions
within each destination. Ask everyone for a final comment.

Use one `QuestionRandom` per interview. Convert its value in the half-open
interval from zero to one into a ticket from 1 through 4. Tickets 1 to 3
go to the café and ticket 4 goes to the park. The probabilities apply to
each visitor independently. For a target count across visitors, see
balanced assignments (`ep skills show edsl-shared-state --reference references/balanced-arms.md`).

```python
from edsl import QuestionCompute, QuestionFreeText, QuestionRandom, Survey

areas = {"cafe": ["menu", "service"], "park": ["paths", "seating"]}
survey = Survey([
    QuestionRandom(question_name="draw"),
    QuestionCompute(question_name="ticket", question_text="{{ 1 + ((draw.answer * 4) | int) }}"),
    *[QuestionFreeText(question_name=name, question_text=f"How was the {name}?")
      for names in areas.values() for name in names],
    QuestionFreeText(question_name="comment", question_text="Any other comments?"),
])
for name in survey.question_names:
    survey.add_question_group(name, name, "page_" + name)
for place, names in areas.items():
    skip = "{{ ticket.answer }} > 3" if place == "cafe" else "{{ ticket.answer }} <= 3"
    for name in names:
        survey.add_skip_rule(name, skip)
    survey = survey.randomize_block_order(place, {name + "_block": [name] for name in names})
survey.git.save("tickets.ep", sync_coop=False)
saved = Survey.git.load("tickets.ep", sync_coop=False)

for value, number in [(0, 1), (0.25, 2), (0.5, 3), (0.75 - 2**-53, 3),
                      (0.75, 4), (1 - 2**-53, 4)]:
    ticket = saved["ticket"].answer_question_directly({"draw": {"answer": value}})
    assert ticket["answer"] == number
    answers = {"draw": value, "ticket": number}
    expected = areas["cafe" if number <= 3 else "park"]
    routes = set()
    for seed in range(24):
        order = saved.draw_question_plan(order_seed=seed)["order"]
        page = saved.next_group(order=order)
        path = []
        while not page["is_end"]:
            path.extend(page["question_names"])
            assert len(path) <= len(order)
            page = saved.next_group(page["group_name"], answers, order=order)
        routes.add(tuple(path))
    assert routes == {("draw", "ticket", *pair, "comment")
                      for pair in [expected, expected[::-1]]}
```

Inspect `ep surveys show tickets.ep`. A question in the saved plan can
still be skipped. Check the route after applying the submitted ticket.

For a Qualtrics import, compare the inclusive bounds on the
`random_integer` assignment in the report with each source predicate.
A rule for values up to 22 followed by one for values above 23 leaves
ticket 23 outside both blocks. Test the gap and confirm the intended route
with the author. Keep the same ticket on refresh. Supply contact fields
through scenarios and any required response-quality inputs separately.
