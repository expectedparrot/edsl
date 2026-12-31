# Keep a quota check with its shuffled section

Ask about a purchase and a delivery in random order. After someone names
a purchase, stop if one buyer has already finished. Someone who skips
the purchase question can still finish. Count a buyer only at the end.

Use a full shuffle of two sections. Put the state read and its compute
question together immediately after the purchase question. Use the saved
answer for routing. Keep the receipt outside the shuffle so answering
the first section never counts as completing the survey.

```python
from edsl import Agent, Model, QuestionCompute, QuestionFreeText, Survey
from edsl.sharedstate import SharedState, SharedStateMap, completion_quota, current
from edsl.sharedstate.completion_quota import quota_answer_template

state = SharedStateMap(SharedState(buyers=completion_quota(1)))
buyers = state.by("purchase-study").buyers
survey = Survey([
    QuestionFreeText(question_name="purchase", question_text="What did you buy?"),
    buyers.read(),
    QuestionCompute(question_name="availability", result_type="text",
                    question_text=quota_answer_template("buyers")),
    QuestionFreeText(question_name="delivery", question_text="How was delivery?"),
    QuestionFreeText(question_name="closing", question_text="Any other comments?"),
    buyers.record(respondent_id=current.agent.respondent_id),
    buyers.read(),
    QuestionCompute(question_name="receipt", result_type="text",
                    question_text=quota_answer_template("buyers", record=True)),
])
survey.add_skip_rule("availability", "not {{ purchase.answer }}")
survey.add_stop_rule("availability", "{{ availability.answer }} != 'open'")
survey.add_skip_rule("receipt", "{{ availability.answer if availability else 'None' }} != 'open'")
survey = survey.randomize_block_order("topics", {
    "shopping": ["purchase", "availability"], "shipping": ["delivery"],
})
survey.git.save("buyers.ep", sync_coop=False)
saved = Survey.git.load("buyers.ep", sync_coop=False)

orders = {tuple(saved.draw_question_plan(order_seed=i)["order"]) for i in range(24)}
assert orders == {
    ("purchase", "availability", "delivery", "closing", "receipt"),
    ("delivery", "purchase", "availability", "closing", "receipt"),
}

def answer(self, question, scenario):
    return self.traits["item"] if question.question_name == "purchase" else "Fine"

def visit(rid, item):
    agent = Agent(traits={"respondent_id": rid, "item": item})
    agent.add_direct_question_answering_method(answer)
    return saved.by(agent).by(Model("test")).run(
        cache=False, disable_remote_inference=True, disable_remote_cache=True,
        progress_bar=False, stop_on_exceptions=True,
    )[0].answer

skipped = visit("zero", "")
assert not skipped.get("receipt") and skipped["closing"] == "Fine"
first = visit("one", "Milk")
assert first["availability"] == "open" and first["receipt"] == "counted"
second = visit("two", "Coffee")
assert second["availability"] == "met" and not second.get("closing")
assert not second.get("receipt")
blank = visit("three", "")
assert blank["closing"] == "Fine" and not blank.get("availability")
assert not blank.get("receipt")
```

Run `ep surveys show buyers.ep` and inspect `data.completion_quotas` and
`data.randomization_guides`. Use a stable respondent ID and a persistent
shared scope in the field. A check reserves no capacity. Concurrent buyers
can both pass the check and finish above the limit. For balanced exposure
across respondents, use [balanced draws](balanced-randomizers.md).
