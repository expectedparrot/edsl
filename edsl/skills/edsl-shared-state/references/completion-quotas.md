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
the last question on the triggering page or a required field assignment.
For combined limits and routing, see [mixed quotas](mixed-quotas.md). Check `exit_question` for
`QuotaMet`. By default Qualtrics counts the over-quota exit. Check
`exit_records` for those writes. With `CountQuotas=No` the automatic exit
should have no write. Replay a match below the limit, a match after it
fills, and a nonmatch. A draft missing a terminal `question` is unresolved.

### Check segment codes assigned by branches

For an age split such as 18–39 and 40–95, assign a distinct nonempty
code to each branch and condition each automatic quota on its code.
Use one numeric answer and disjoint bounds. For a single-choice split,
each fixed option should belong to at most one segment. In an imported
survey, compare `checks[].after` against the code written by that branch.
Try 39, 40 and an out-of-range answer. Fill each segment separately and
verify that the next match stops without filling the other segment.

When branches overlap, [track each assignment](multi-page-quotas.md).
Inspect `segment_versions` to see the ordered codes and `terminal_matches`
to find the explicit exits that count a completion.

For a time screen, compare the attempt seconds in
`data.elapsed_seconds_field` at the threshold and one second above and
below it. Coopr supplies this clock. For an offline rehearsal supply an
integer scenario value. Verify that an excluded speed screen skips all
completion writes. Resolve any `review_redirect` flags before deployment.
When uncounted stops differ only by unavailable URLs, inspect all quota
check answers to identify simultaneous matches.

## Close a survey to new respondents when a quota fills

If the brief includes shuffled screening pages, put each exclusion code
and stop inside the same section as its check. Use one guard for both
steps. Test both orders against a fresh counter with a limit of one. When
only successful completions count, each early stop should leave a place
available. A successful finish should close the next entry. For imports,
compare `data.exit_writes` with `data.completion_quotas[].exit_records`.

Stop accepting new shoppers after one East shopper completes the form.
People who started before the threshold can finish. This differs from
screening East shoppers after they tell you which store they visited.
Here the threshold closes the survey to everyone, including West shoppers.

```python
from edsl import Agent, Model, QuestionCompute, QuestionMultipleChoice, Survey
from edsl.coop.coop_humanize_schema import validate_humanize_schema
from edsl.sharedstate import SharedState, SharedStateMap, completion_quota, current

states = SharedStateMap(SharedState(east=completion_quota(1)))
east = states.by("wave-one").east
survey = Survey([
    east.read(),
    QuestionCompute(question_name="entry", result_type="text",
                    question_text="{{ 'met' if shared_state.east.met else 'open' }}"),
    QuestionMultipleChoice(question_name="store", question_text="Which store?",
                           question_options=["East", "West"]),
    east.record(respondent_id=current.agent.respondent_id),
    east.read(),
    QuestionCompute(question_name="receipt", result_type="text",
                    question_text="{{ 'counted' if shared_state.east.counted else 'error' }}"),
])
survey.add_stop_rule("entry", "{{ entry.answer }} != 'open'")
survey.add_skip_rule("receipt", "{{ store.answer }} != 'East'")
schema = {"survey": {"entry_quota": {
    "question": "entry", "closed_text": "This wave is full. Thank you!"
}}}
survey.git.save("wave.ep", sync_coop=False)
saved = Survey.git.load("wave.ep", sync_coop=False)
validate_humanize_schema(saved, schema)

def answer(self, question, scenario):
    return self.traits["shop"]

def visit(rid, shop):
    person = Agent(traits={"respondent_id": rid, "shop": shop})
    person.add_direct_question_answering_method(answer)
    return saved.by(person).by(Model("test")).run(
        cache=False, disable_remote_inference=True, disable_remote_cache=True,
        progress_bar=False, stop_on_exceptions=True,
    )[0].answer

assert visit("1", "West")["store"] == "West"
assert visit("2", "East")["receipt"] == "counted"
blocked = visit("3", "West")
assert blocked["entry"] == "met" and not blocked.get("store")
```

Keep the schema alongside the saved survey and pass it to Humanize. Coopr
checks the first read before opening a response. Test with two in-progress
attempts. Finish one as East, try a fresh link, then reload and finish the
other attempt. Confirm the fresh visitor saw the closed message and left
no response. For a QSF import, inspect `data.entry_quota` and
`data.completion_quotas`. Restore a missing inactive message with the same
library mapping used for completion text.

## Close admission when every treatment fills

For “show one available treatment and close when both are full”, create
one fixed-scope `completion_quota` per treatment. Put their reads on the
first `QuestionCompute` in treatment order. Use
`quota_pool_template(["east", "west"])` from
`edsl.sharedstate.completion_quota` as its text and set `result_type="json"`.
Pass its answer to the balanced allocator as eligible indices and stop
on an empty pool. Set `survey.entry_quota` to
`{"question": "pool", "all_of": ["east", "west"]}` if the first question
is named `pool`. Use the same names and order everywhere.

Guard each record step by the chosen index and any completion criterion.
Check that abandoning an interview affects assignment balance only.
Fill East, verify a new visitor sees West, fill West and check admission
closes. Coopr retains the pool from entry for open attempts, so leave
room for late completions. QSF imports expose these bindings in
`data.entry_quota.all_of` and `data.completion_quotas`.

## Count combinations of answers

For a brief with two stores and two age bands, create four
`completion_quota` machines in one `SharedStateMap`. Use a separate name
for each pair, such as `east_younger`. Read the counter specified by each
branch. At each counting exit, guard the record step with both answers
so only the matching cell increments. Leave out the record step on a
no-count screen. Verify all four cells, an uncovered answer, a repeated
respondent ID and a full cell next to an open one.

A balanced pick-one draw can give several slots to the same outcome.
For example, one eligible branch writes a group label and four separate
slots end the survey. Keep all five slot IDs in the balanced allocator.
Once the group quota fills, remove only its slot from the eligible list.
When draws are nested, reserve an inner slot only on the selected path.

After QSF import with `--allocation-scope`, inspect `data.allocations`.
Compare `quota_reads`, the saved `eligible_question` answer and the chosen
slot against each leaf draw’s `alternatives`. Match its `flow_id` to
`data.completion_quotas[].exit_records[].flow_ids`. Those exits share one
write per matching counter, using answers and fields available at the
draw. An exit with `CountQuotas=No` keeps its slot but skips that write.
Test an open group, a full group and an early exit. Check that an early
exit skips the normal completion write even when both conditions match.

For a cross quota used in a branch or an automatic exit, inspect `data.completion_quotas`
after `ep surveys import-qsf` with `--allocation-scope`. Each cell has
its own shared counter. The `subquota_id` is the zero-based index in
`CrossLogicDef`. The `cell_id` gives the coordinates, such as `1X0`.
A branch can read a different cell from the one the respondent matches.
Check the authored index even when the respondent's answers suggest a
different cell.

EDSL compares completed interviews with the exported `source_occurrences`.
For 1.25 the first whole count at or above the threshold is 2, shown as
`limit`. Check fractional thresholds against the original study before
launch. The importer checks the complete grid against its percentage
axes. A saved integer `OverrideOccurrences` must agree with that cell's
`Occurrences`. The report retains both `override_occurrences` and the
original `percentage_target`. For example, a target of 5.26 becomes a
limit of 6 unless the source explicitly sets the cell to 5.

To build a comparable study, collect age as a number and group membership
as a single choice. Use one `completion_quota(limit)` per combination.
Read the matching counter once both answers have been submitted. If full,
end the interview before the next page. Record a qualifying completion
only at the appropriate exit. A separate overall counter can be checked
at entry and again before the final write.

The importer recognizes single-choice axes and a numeric interval with
inclusive integer bounds. Test both endpoints, both adjacent values and
a different group. Fill one cell and confirm that a neighboring cell
stays open. Check `exit_question` and `discard_on_exit` on the automatic
stop. When the source excludes that exit from counts, neither the cell
nor an overall counter should advance.

## Resolve competing exit rules

Inspect `data.quota_exit_conflicts` after `ep surveys import-qsf`. Compare
`count_on_exit` for all IDs on each affected page. Confirm the winning
order with the author. Never infer priority from the file order or from
`PlaceInAll`. Repeat `--quota-exit-priority QO_region --quota-exit-priority QO_age`
with the actual IDs, highest first, and use `--allocation-scope wave1`.
Verify the reported `checks[].exit_priority` and replay both limits
together and separately. Only full matching quotas compete. The winning
exit counts every reached match or excludes the whole response from
quota counts. When building from scratch, read all counters on the page
before any writes and test exit conditions in the confirmed order.
