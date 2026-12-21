# Shuffle sections and keep a closing question on each page

Shuffle sections and questions within each section but keep the comment last.
Ask about food and service on separate pages. Randomize which page comes
first. Within each page, shuffle the first two prompts. End each page with a
comment about that topic.

Check whether the brief says “end each section with a comment” or “end
the survey with a comment.” For one survey-wide comment, put it after
all the blocks as in [nested shuffles](nested-shuffles.md). For one
comment per section, use a distinct answer key for each comment.

Put all three questions in each block and its matching page group. Give
only the first two names to the inner order. Use separate answer keys even
when prompts repeat. For a live human survey, use group presentation.

```python
from edsl import QuestionFreeText, Survey

pages = {}
questions = []
for topic in ("food", "service"):
    names = []
    for key, prompt in [("first", "What did you like about the"),
                        ("second", "What would you change about the"),
                        ("last", "Any other thoughts about the")]:
        name = f"{topic}_{key}"
        questions.append(QuestionFreeText(question_name=name, question_text=f"{prompt} {topic}?"))
        names.append(name)
    pages[topic] = names

survey = Survey(questions)
for topic, names in pages.items():
    survey.add_question_group(names[0], names[-1], topic)
survey.randomize_block_order("topics", pages)
for topic, names in pages.items():
    survey.randomize_question_order(f"{topic}_ratings", names[:2], fixed_page_slots=True)
survey.git.save("comments.ep", sync_coop=False)

saved = Survey.git.load("comments.ep", sync_coop=False)
orders = set()
for seed in range(128):
    plan = saved.draw_question_plan(order_seed=seed)
    order = plan["order"]
    orders.add(tuple(order))
    for i, topic in enumerate(plan["block_order"]["topics"]):
        group = order[3*i:3*i+3]
        assert set(group[:2]) == set(pages[topic][:2])
        assert group[-1] == pages[topic][-1]
    assert saved.next_group(order=order)["question_names"] == order[:3]
assert len(orders) == 8
```

Run `ep surveys show comments.ep`. Check the full three-question blocks
and two smaller pools with `fixed_page_slots` enabled. There are two page
orders and two orders on each page, giving eight plans. If everyone must
see every question, leave the sample size unset.

If importing a QSF, inspect `data.recovered_question_orders`. Compare each
`appended_fixed_id` with `witness_block` in the original file. A parallel
page with matching wording and layout provides evidence for the closing
position. Confirm the intended placement with the author if it matters
for analysis. See [QSF migration](qualtrics-migration.md) for other edits.
