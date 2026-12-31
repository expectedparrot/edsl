# Combine automatic and branching quotas

Close the study after two completed reviews. Ask the first East shopper an
extra question. Later East shoppers can still finish until the overall
quota fills. Count each completed East review toward both totals.

When importing, compare `data.inactive_quotas` with
`data.completion_quotas`. A stale condition on an unplaced question
can be unreachable even when another counter in the same group remains
live. Check both before restoring a deleted block. A passive counter
marked `record_only` can count completions without ever closing the
study. Rehearse an excluded exit, then a counted completion and another
eligible response after the threshold.

For a numeric jump at the end of a page, read every applicable counter
before jumping to the next block. For example, when age and region share
a page, test below and above the cutoff with the same region. Check
`after_check` on the imported skip. The first person who meets the
region quota can still skip the remaining demographics. A later respondent
in that full region should get the quota exit first.

Use two independent counters. Read each before its decision. Only the
overall counter gets a stop rule. Apply the eligibility rule to the East
recording step as well as the extra question. Here a full-study exit
records neither counter.

```python
from edsl import Agent, Model, QuestionCompute, QuestionFreeText, QuestionMultipleChoice, Survey
from edsl.sharedstate import SharedState, SharedStateMap, completion_quota, current

scope = "shopper-study"
total = SharedStateMap(SharedState(total=completion_quota(2))).by(scope).total
east = SharedStateMap(SharedState(east=completion_quota(1))).by(scope).east

def observe(name, counter):
    return [counter.read(), QuestionCompute(
        question_name=name + "_status", result_type="text",
        question_text="{{ 'met' if shared_state." + name + ".met else 'open' }}",
    )]

def record(name, counter):
    return [counter.record(respondent_id=current.agent.respondent_id), counter.read(),
            QuestionCompute(question_name=name + "_receipt", result_type="text",
                question_text="{{ 'counted' if shared_state." + name + ".counted else 'error' }}")]

survey = Survey([
    QuestionMultipleChoice(question_name="store", question_text="Which store?",
                           question_options=["East", "West"]),
    *observe("total", total),
    *observe("east", east),
    QuestionFreeText(question_name="detail", question_text="What stood out at East?"),
    QuestionFreeText(question_name="review", question_text="How was your visit?"),
    *record("east", east),
    *record("total", total),
])
survey.add_stop_rule("total_status", "{{ total_status.answer }} == 'met'")
survey.add_skip_rule("detail", "{{ store.answer }} != 'East' or {{ east_status.answer }} == 'met'")
survey.add_skip_rule("east_receipt", "{{ store.answer }} != 'East'")
survey.git.save("reviews.ep", sync_coop=False)
saved = Survey.git.load("reviews.ep", sync_coop=False)

def answer(self, question, scenario):
    return self.traits["shop"] if question.question_name == "store" else "Good"

def visit(rid, shop):
    agent = Agent(traits={"respondent_id": rid, "shop": shop})
    agent.add_direct_question_answering_method(answer)
    return saved.by(agent).by(Model("test")).run(
        cache=False, disable_remote_inference=True, disable_remote_cache=True,
        progress_bar=False, stop_on_exceptions=True,
    )[0].answer

first = visit("1", "East")
assert first["detail"] == "Good" and first["east_receipt"] == first["total_receipt"] == "counted"
second = visit("2", "East")
assert second["east_status"] == "met" and not second.get("detail")
assert second["review"] == "Good" and second["east_receipt"] == second["total_receipt"] == "counted"
closed = visit("3", "West")
assert closed["total_status"] == "met" and not closed.get("review")
assert not closed.get("total_receipt") and not closed.get("east_receipt")
```

Run `ep surveys show reviews.ep` and check the two sets of
`record_questions` in `data.completion_quotas`. Try West first with fresh
state and verify that only the overall count changes. Concurrent readers
can both find the last place open. Use reservations for a strict cap.

For a Qualtrics import, compare `checks[].flow_id` for explicit reads with
`checks[].after` for the first point where a match can be decided. Check
`exit_records` on **each** counter when an early exit counts. The source
dashboard flag never grants access to the new study.

## Hide a question at a completion limit

To stop showing an invitation after enough people agree, add a
`completion_quota` read before the invitation page. Apply a skip rule to the
invitation when the read returns `met`. Check the submitted acceptance choice
and record once per respondent at qualifying exits. Include a normal follow-up
on the same page and verify it remains visible after the invitation disappears.

After QSF import, inspect `data.completion_quotas`. Match the page read
(`before_qid`) to `hidden_qid` and the source predicate to `counted_qid`.
If a different message supplies the count, hiding the invitation does not
cancel that message's contribution. When a draw also uses this quota, balance
only the eligible alternatives and test an empty pool. Keep the same study
scope and state storage for the whole rehearsal. Try a decline, an acceptance
and a third attempt with the limit set to one.

## Close admission and track several segments

When a brief says to close after 100 completions and report East and West
totals separately, put the overall read before the first page. Bind that
question to `survey.entry_quota.question` in Humanize. Create one
`completion_quota` per segment and skip its record step on a nonmatch.
Only the overall read has a stop rule for a full counter. Use the same
respondent ID for all matching writes.

For QSF imports, check `data.entry_quota` for the admission gate and
`data.completion_quotas` for each segment marked `record_only`. Test a
segment reaching its limit while the overall counter is open. A new
respondent can still start. Then fill the overall counter and try a new
session in another segment. Also test a screen-out before the final
completion field is assigned.
