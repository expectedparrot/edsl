# Compare two bids and draw one eligible block

Ask for bids on a coat and a bag. If the bids differ, the follow-up
about tradeoffs qualifies. If the coat bid is higher, the follow-up about
warmth also qualifies. Pick one qualifying topic uniformly. Shuffle its
two pages, then ask everyone for a comment. Ties and missing bids go
straight to the comment.

## Build from a brief

Use a saved random number for the choice and a separate native block order
for each topic. Check for missing numbers before comparing them. Otherwise
a blank answer could pass the inequality test.

```python
from edsl import QuestionCompute, QuestionFreeText, QuestionNumerical, QuestionRandom, Survey

topics = {
    "trade": {"reason": "Why did you bid more for one?", "switch": "What might change your mind?"},
    "warm": {"winter": "How cold are your winters?", "layers": "What layers do you wear?"},
}
survey = Survey([
    QuestionNumerical(question_name="coat", question_text="What would you pay for the coat?"),
    QuestionNumerical(question_name="bag", question_text="What would you pay for the bag?"),
    QuestionCompute(question_name="pool", result_type="json", question_text="""
        {% set a = coat.answer if coat is defined else none %}
        {% set b = bag.answer if bag is defined else none %}
        {% set valid = a is number and a is not boolean and b is number and b is not boolean %}
        {{ ((['trade'] if valid and a != b else []) +
            (['warm'] if valid and a > b else [])) | tojson }}
    """),
    QuestionRandom(question_name="ticket"),
    QuestionCompute(question_name="topic", result_type="text",
                    question_text="{{ pool.answer[(ticket.answer * (pool.answer | length)) | int] }}"),
    *[QuestionFreeText(question_name=k, question_text=v)
      for pages in topics.values() for k, v in pages.items()],
    QuestionFreeText(question_name="comment", question_text="Any comments?"),
])
for name in survey.question_names:
    survey.add_question_group(name, name, "page_" + name)
for name in ("ticket", "topic"):
    survey.add_skip_rule(name, "{{ pool.answer }} == []")
for key, pages in topics.items():
    survey.randomize_block_order(key, {name + "_page": [name] for name in pages})
    for name in pages:
        survey.add_skip_rule(name, repr(key) + " != {{ topic.answer if topic else None }}")
survey.git.save("bids.ep", sync_coop=False)

saved = Survey.git.load("bids.ep", sync_coop=False)
for a, b, expected in [(None, 2, []), (0, 0, []), (1, 2, ["trade"]), (2, 1, ["trade", "warm"])]:
    answers = {"coat": {"answer": a}, "bag": {"answer": b}}
    pool = saved["pool"].answer_question_directly(answers)["answer"]
    assert pool == expected
    for ticket in (0.0, 0.5, 0.999):
        values = {"pool": pool}
        if pool:
            args = {"pool": {"answer": pool}, "ticket": {"answer": ticket}}
            chosen = saved["topic"].answer_question_directly(args)["answer"]
            assert chosen == pool[0 if ticket < 0.5 else -1]
            values.update(ticket=ticket, topic=chosen)
        visible = set()
        for seed in range(16):
            order = saved.draw_question_plan(order_seed=seed)["order"]
            page = saved.next_group(order=order)
            seen = []
            while not page["is_end"]:
                assert len(seen) < len(order)
                seen.extend(page["question_names"])
                page = saved.next_group(page["group_name"], values, order=order)
            assert seen[-1] == "comment"
            if pool:
                assert set(seen[5:-1]) == set(topics[chosen])
                visible.add(tuple(seen[5:-1]))
            else:
                assert seen == ["coat", "bag", "pool", "comment"]
        if pool:
            assert len(visible) == 2
```

## Check the import

For a QSF, inspect `data.uniform_eligible_subsets` from `ep surveys import-qsf`.
Follow the pool, saved draw and alternative IDs. For an empty pool, neither
the ticket nor its selection should have an answer. For a full permutation,
all qualifying sections run. A shuffled sibling cannot establish an earlier
submission. To balance counts across people, see
eligible block samples (`ep skills show edsl-shared-state --reference references/eligible-block-samples.md`).
