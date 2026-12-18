# Count a respondent who qualifies on either page

A visitor who used the bus on Monday or Tuesday counts toward a single
completion quota. Check the limit on the first qualifying answer. If the
visitor used the bus twice, one completed survey still counts once.

Give each visitor a stable respondent ID. Use the same saved survey and
scope throughout the study. A read observes a count. Other participants
can finish before this visitor does, so concurrent starts can exceed a
completion target.

```python
from edsl import Agent, Model, QuestionCompute, QuestionFreeText, Survey
from edsl.sharedstate import SharedState, SharedStateMap, completion_quota, current

state = SharedStateMap(SharedState(riders=completion_quota(1)))
riders = state.by("travel").riders

def check(day):
    return [
        QuestionFreeText(question_name=day, question_text=f"How did you travel on {day}?"),
        riders.read(),
        QuestionCompute(question_name=day + "_check", result_type="text",
                        question_text="{{ 'full' if shared_state.riders.met else 'open' }}"),
    ]

survey = Survey([
    *check("monday"), *check("tuesday"),
    QuestionFreeText(question_name="detail", question_text="Tell us about the trip."),
    riders.record(respondent_id=current.agent.respondent_id),
    riders.read(),
    QuestionCompute(question_name="receipt", result_type="text",
                    question_text="{{ 'counted' if shared_state.riders.counted else 'error' }}"),
])
survey.add_skip_rule("monday_check", "{{ monday.answer }} != 'Bus'")
survey.add_skip_rule("tuesday_check", "{{ monday.answer }} == 'Bus' or {{ tuesday.answer }} != 'Bus'")
for day in ("monday", "tuesday"):
    survey.add_stop_rule(day + "_check", "{{ " + day + "_check.answer }} == 'full'")
survey.add_skip_rule("receipt", "{{ monday.answer }} != 'Bus' and {{ tuesday.answer }} != 'Bus'")
survey.git.save("travel.ep", sync_coop=False)
saved = Survey.git.load("travel.ep", sync_coop=False)

def answer(self, question, scenario):
    return self.traits.get("ride_" + question.question_name, "Fine")

def visit(rid, monday, tuesday):
    person = Agent(traits=dict(respondent_id=rid, ride_monday=monday, ride_tuesday=tuesday))
    person.add_direct_question_answering_method(answer)
    return saved.by(person).by(Model("test")).run(
        cache=False, disable_remote_inference=True, disable_remote_cache=True,
        progress_bar=False, stop_on_exceptions=True,
    )[0].answer

both = visit("a", "Bus", "Bus")
assert both["receipt"] == "counted" and not both.get("tuesday_check")
assert not visit("b", "Bus", "Walk").get("tuesday")
late = visit("c", "Walk", "Bus")
assert late["tuesday_check"] == "full" and not late.get("detail")
neither = visit("d", "Walk", "Walk")
assert neither["detail"] == "Fine" and not neither.get("receipt")
```

Run `ep surveys show travel.ep` to inspect the saved survey. When importing
a QSF, inspect `data.completion_quotas[].checks` and use the exit marker
for the page that matched. A jump in `data.deferred_jumps` runs after
the applicable quota checks on that page, even when the same choice
triggers both. Test with the counter open and full.

For a design where an early choice or a later numerical answer qualifies,
use the same state handle for both checks. Guard the later check with
a submitted value and no earlier match. Test zero, a value at the
threshold and an unanswered page. Put any block jump after the stopping
rule and count each respondent at most once. When the design requires
both answers, wait for both before checking the counter.

If the same scalar question appears on separate branches, use one
counter and a distinct check per visit. Guard each check with the route
and the presence of that visit’s answer. Include zero for a numerical
response. Test a skipped route and a full quota on each path. When the
exit counts, match the write to its own `exit_question` in the import
report. The source quota ID alone can refer to several stops.

### Quotas that change during a survey

For a brief such as “hide registration when the group is full”, use one
completion counter per group. Read it once before the registration page.
Use the same observation for both the closed message and the questions
shown while open. On the next page, read again. If a visible text entry
triggers the quota, test that it was shown as well as filled. Hide it after
an edit and verify that the saved text cannot trigger an exit.

For a group code supplied with the invitation, start with a ScenarioList
column. If a branch can replace the code, save a new value that falls back
to the previous one on the other route. Read the relevant counter again
only when the code changes. At a counting exit, use the latest matching
code. A participant who moved from East to West should count in West
alone. Also test a blank replacement, an unchanged code and a full group
at each check. End the interview immediately on a full automatic quota
and respect the exit's counting policy.

After import, inspect `data.completion_quotas` in the CLI result. In
`checks`, `display_page` identifies a visibility read within the named
flow visit. A check with `after` tests for a match and can trigger its own
`exit_question`. The ordered names in `recipient_versions` identify the
incoming code and subsequent replacements. For an undeclared contact
field, supply the exact key listed in `contact_inputs`, including spaces.
Check that the editor and the quota condition agree on the spelling.
A missing value cannot match a nonempty code.

A later field assignment can make an earlier answer eligible. For example,
suppose a panel supplies `ready` and the survey writes `ready=yes` after
the main task. The quota requires a selected region and `ready=yes`.
Keep both versions of the field. Check the incoming value when the region
page submits, then check the new value if the quota has not already
matched. A full quota stops the respondent at the first matching check.
An open match counts once on completion. In the CLI, `recipient_gate`
lists the two field names in order. Try an incoming yes, no and blank
with a full counter and an open counter. An entire page may shuffle if
all choices used in the condition still submit together.

When an overall panel quota ID is missing, check
`data.inferred_quota_references`. With an allocation scope, the draft
can use a single existing completion counter when the entry branch
sets `gc=3` with a quota reason, all early exits exclude counts and
only the final completion writes `gc=1`. The limit comes from the
counter's `Occurrences` field. A number in a display label can be stale.

Confirm the counter and limit before fielding. The draft warns and
`--strict` stops before saving. For confirmation, copy
`data.quota_references`, fill in `replacement_id` and pass the JSON to
`--quota-references`. The confirmed mapping takes precedence. To test
a new design, use a shared completion counter. Start one below the
limit, finish one eligible session and verify the next entrant stops
before the first question without changing any counts.

**Review a duplicate outside a panel group.** With an allocation scope,
inspect `data.inferred_quota_membership`. A draft can use the only
selected `PlaceInAll` group's explicit list when the named counters
share a quota exit URL and suppress increments. One unreferenced
counter named `New Quota` outside that group must repeat exactly one
listed condition, have a limit of 100 and use the default message.
The original definition stays in the source. This is an inference
about the panel design. It can change eligibility and exit counts.

For example, with limits of 100 outside the group and 130 inside,
test otherwise eligible attempts 100, 101, 130 and 131 under each
decision. Check the exit flag, counter increments and any earlier
limits. The CLI warns and `--strict` stops before saving. To confirm
or override the draft, copy `data.quota_membership`, preserve the IDs
and limits and set `include` to `false` or `true`. Pass the JSON using
`--quota-membership membership.json`. If including the counter, check
`data.quota_exit_conflicts` before choosing an exit order.

A QSF may declare an automatic counter outside its only `PlaceInAll`
group. Inspect `data.quota_membership` before enabling it. Each unlisted
ID has its original `group_id`, `limit` and an unset `include`. Ask the
author whether the counter belongs in the group. Copy the mapping to a
JSON file and fill in every `include` with a confirmed boolean. Keep
the IDs and limits intact. A false decision leaves the definition in
the source and omits it from execution. A referenced counter cannot
be excluded.

```bash
ep surveys import-qsf study.qsf -o review.ep --allocation-scope wave1
ep surveys import-qsf study.qsf -o confirmed.ep --allocation-scope wave1 --quota-membership membership.json
```

In Python, pass the same mapping as `quota_membership` to `import_qsf`.
Review `data.quota_exit_conflicts` again after confirming membership.
If two full counters could stop the same person with different counting
policies, supply a separate confirmed order using `--quota-exit-priority`
once per ID, highest first. The order of the exported definitions does
not establish priority.

For branches that assign a segment without an incoming column, inspect
`segment_versions`. A skipped assignment keeps the previous value. A new
code checks the new quota immediately. If either check sees a full segment,
that stage ends the interview. Otherwise only the current segment counts at
completion. Test a respondent who qualifies for both branches and one who
qualifies for neither.

Use `terminal_matches` to locate completion codes written just before an
explicit stop. A passive counter reads the code only on a matching,
countable exit. Verify that a screen-out, an unrelated exit and a natural
finish all leave it unchanged. When a page also has forward jumps, inspect
`data.deferred_jumps` and check that a full quota takes precedence.

A single flow declaration can contain a random integer and arithmetic
on independent contact columns. To compare the integer with a later text
entry, save the draw once and pipe that same value into the message and
the branch. Test both an entry containing the displayed digits and an
entry that omits them. Use this comparison only for survey routing.
