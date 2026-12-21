# Balance offers and reuse the assigned treatment in the passage and matrix labels

Give half the shoppers free delivery and half a pickup discount. Describe
the offer and name it in the rating scale. Save one reservation per shopper.
A second draw for the column labels could ask about the wrong offer.

## Build and save

Use a study-specific scope and stable respondent IDs. Keep the assignment
code for analysis. Derive the displayed name once and use it in the passage
and in both endpoints. Keep the row keys identical across treatments.

```python
from edsl import QuestionCompute, QuestionMatrix, Survey
from edsl.sharedstate import SharedState, SharedStateMap, balanced_allocator, current
from edsl.sharedstate.balanced_allocation import allocation_answer_template

offers = {"delivery": "free delivery", "pickup": "a pickup discount"}
state = SharedState(offer=balanced_allocator(list(offers)))
draw = SharedStateMap(state).by("checkout-study").offer
survey = Survey([
    draw.allocate(respondent_id=current.agent.respondent_id),
    draw.read(),
    QuestionCompute(question_name="arm", result_type="text",
                    question_text=allocation_answer_template("offer", 1)),
    QuestionCompute(question_name="benefit", result_type="text",
                    question_text="{{ " + repr(offers) + "[arm.answer] }}"),
    QuestionMatrix(
        question_name="ratings",
        question_text="Your next order includes {{ benefit.answer | verbatim }}. "
                      "Compare the offer with each alternative.",
        question_items=["A $2 coupon", "Double points"],
        question_options=["Prefer {{ benefit.answer | verbatim }}", "No preference",
                          "Prefer the alternative over {{ benefit.answer | verbatim }}"],
    ),
])
survey.git.save("checkout.ep", sync_coop=False)
```

## Check both treatments

Run `ep surveys show checkout.ep` and check for one balanced allocation of
size one. Reopen the file and force each possible saved code in a rendering
test. Verify the exact wording, column order, unique labels and a valid
answer for every arm. This checks presentation independently of draw order.

```python
from edsl import Survey

saved = Survey.git.load("checkout.ep", sync_coop=False)
for code, expected in [("delivery", "free delivery"), ("pickup", "a pickup discount")]:
    context = {"arm": {"answer": code}}
    context["benefit"] = saved["benefit"].answer_question_directly(context)
    grid = saved["ratings"].render(context)
    assert grid.question_text.startswith(f"Your next order includes {expected}.")
    labels = grid.question_options
    assert labels == [f"Prefer {expected}", "No preference",
                      f"Prefer the alternative over {expected}"]
    assert len(set(labels)) == len(labels)
    answers = {"A $2 coupon": labels[0], "Double points": labels[2]}
    assert grid.create_response_model()(answer=answers).model_dump()["answer"] == answers
```

For a [local run with multiple shoppers](balanced-arms.md), count writes
and exposures separately. A reservation advances the count even when
someone leaves before answering. Compare column positions across arms
using the saved code and the labels displayed to each shopper.
