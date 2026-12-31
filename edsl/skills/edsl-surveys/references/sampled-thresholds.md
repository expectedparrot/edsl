# Compare a bid to a random price

Ask what someone would pay for a notebook in cents. Draw one price from
25, 50, 75 and 100 cents after they answer. Ask about the purchase if their
bid meets or exceeds that price. Otherwise ask what stopped them. A blank
bid skips both follow-ups. Keep the draw and the price in the saved answers
so refreshing the page never requires a second draw.

```python
from edsl import QuestionCompute, QuestionFreeText, QuestionNumerical, QuestionRandom, Survey

survey = Survey([
    QuestionNumerical(question_name="bid", min_value=0, max_decimal_places=0,
                      question_text="What would you pay for a notebook in cents?"),
    QuestionRandom(question_name="draw"),
    QuestionCompute(question_name="price", question_text="{{ 25 * (1 + ((draw.answer * 4) | int)) }}"),
    QuestionFreeText(question_name="purchase", question_text="What made it worth {{ price.answer }} cents?"),
    QuestionFreeText(question_name="decline", question_text="What stopped you at {{ price.answer }} cents?"),
    QuestionFreeText(question_name="comment", question_text="Any comments?"),
])
for name, comparison in [("purchase", ">="), ("decline", "<")]:
    survey.add_skip_rule(name, "not ('{{ bid is defined and bid.answer is number and "
                         "bid.answer " + comparison + " price.answer }}' == 'True')")
survey.git.save("prices.ep", sync_coop=False)

saved = Survey.git.load("prices.ep", sync_coop=False)
for draw, price in [(0, 25), (0.25, 50), (0.5, 75), (1 - 2**-53, 100)]:
    step = saved["price"].answer_question_directly({"draw": {"answer": draw}})
    assert step["answer"] == price
    for bid, target in [(None, "comment"), (0, "decline"), (price - 1, "decline"),
                        (price, "purchase"), (price + 1, "purchase")]:
        answers = {"draw.answer": draw, "price.answer": price}
        if bid is not None:
            answers["bid.answer"] = bid
        assert saved.next_question("price", answers).question_name == target
```

Inspect `ep surveys show prices.ep`. Check that both rules read the same
price. For exposure balanced across people, use a shared allocator for
the offer and keep the respondent’s bid separate from its reservation.

When importing a QSF, a numeric answer can be copied into a field after
a shuffled section. Verify that the copy refers to a unique question and
that any later skipped assignment forwards the previous value. Confirm
the units of each operand and test a missing answer, zero and equality.
