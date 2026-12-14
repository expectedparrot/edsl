# Stop when a completion quota is full

Ask shoppers which store they visited. After one East shopper finishes,
screen out later East shoppers. West stays open. In this example the
screened-out shoppers do not increment the counter.

Use one saved survey and a stable respondent ID per person. The read after
the screener observes completed interviews. It never reserves capacity.
Two people who check before either finishes can both proceed.

```python
from edsl import Agent, Model, QuestionCompute, QuestionFreeText, QuestionMultipleChoice, Survey
from edsl.sharedstate import SharedState, SharedStateMap, completion_quota, current

states = SharedStateMap(SharedState(east=completion_quota(1)))
east = states.by("shopper-study").east
survey = Survey([
    QuestionMultipleChoice(question_name="store", question_text="Which store?",
                           question_options=["East", "West"]),
    east.read(),
    QuestionCompute(question_name="status", result_type="text",
                    question_text="{{ 'full' if shared_state.east.met else 'open' }}"),
    QuestionFreeText(question_name="review", question_text="How was your visit?"),
    east.record(respondent_id=current.agent.respondent_id),
    east.read(),
    QuestionCompute(question_name="receipt", result_type="text",
                    question_text="{{ 'counted' if shared_state.east.counted else 'error' }}"),
])
survey.add_stop_rule("status", "{{ store.answer }} == 'East' and {{ status.answer }} == 'full'")
survey.add_skip_rule("receipt", "{{ store.answer }} != 'East'")
survey.git.save("stores.ep", sync_coop=False)
saved = Survey.git.load("stores.ep", sync_coop=False)

def answer(self, question, scenario):
    return self.traits["shop"] if question.question_name == "store" else "Good"

def visit(rid, shop):
    agent = Agent(traits={"respondent_id": rid, "shop": shop})
    agent.add_direct_question_answering_method(answer)
    return saved.by(agent).by(Model("test")).run(
        cache=False, disable_remote_inference=True, disable_remote_cache=True,
        progress_bar=False, stop_on_exceptions=True,
    )[0].answer

assert visit("1", "East")["receipt"] == "counted"
assert visit("2", "East").get("review") is None
west = visit("3", "West")
assert west["review"] == "Good" and not west.get("receipt")
```

Inspect `data.completion_quotas` from `ep surveys show stores.ep`. The
recording step must be after the last required response. Keep the same
state backend and scope when resuming.

For `ep surveys import-qsf`, supply `--allocation-scope` and inspect the
diagnostics. In a supported automatic exit, `checks[].after` identifies
the last question on the triggering page. Check `exit_question` for
`QuotaMet`. By default Qualtrics counts the over-quota exit. Check
`exit_records` for those writes. With `CountQuotas=No` the automatic exit
should have no write. Replay a match below the limit, a match after it
fills, and a nonmatch. A draft missing a terminal `question` is unresolved.
