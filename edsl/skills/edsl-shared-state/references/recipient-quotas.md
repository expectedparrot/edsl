# Limit completed interviews by panel segment

The panel supplies a region before the interview. Accept one completed
review from East. Screen later East visitors before the first page. Leave
West and unclassified visitors outside this counter.

Read the region from the scenario. Give each respondent a stable ID and
use the same study scope across visits. A read observes completed reviews.
Two concurrent visitors can both see an open quota.

```python
from edsl import Agent, Model, QuestionCompute, QuestionFreeText, Scenario, Survey
from edsl.sharedstate import SharedState, SharedStateMap, completion_quota, current

state = SharedStateMap(SharedState(east=completion_quota(1)))
east = state.by("panel-reviews").east
survey = Survey([
    QuestionCompute(question_name="region_code", result_type="text",
                    question_text="{{ scenario.region | default('') | verbatim }}"),
    east.read(),
    QuestionCompute(question_name="status", result_type="text",
                    question_text="{{ 'full' if shared_state.east.met else 'open' }}"),
    QuestionFreeText(question_name="review", question_text="How was your visit?"),
    east.record(respondent_id=current.agent.respondent_id),
    east.read(),
    QuestionCompute(question_name="receipt", result_type="text",
                    question_text="{{ 'counted' if shared_state.east.counted else 'error' }}"),
])
survey.add_stop_rule("status", "{{ region_code.answer }} == 'East' and {{ status.answer }} == 'full'")
survey.add_skip_rule("receipt", "{{ region_code.answer }} != 'East'")
survey.git.save("panel.ep", sync_coop=False)
saved = Survey.git.load("panel.ep", sync_coop=False)

def answer(self, question, scenario):
    return "Good"

def visit(rid, **columns):
    person = Agent(traits={"respondent_id": rid})
    person.add_direct_question_answering_method(answer)
    return saved.by(Scenario(columns)).by(person).by(Model("test")).run(
        cache=False, disable_remote_inference=True, disable_remote_cache=True,
        progress_bar=False, stop_on_exceptions=True,
    )[0].answer

assert visit("a", region="East")["receipt"] == "counted"
assert not visit("b", region="East").get("review")
for result in [visit("c", region="West"), visit("d")]:
    assert result["review"] == "Good" and not result.get("receipt")
```

Run `ep surveys show panel.ep` and inspect `data.completion_quotas`.
For a QSF import, check `data.recipient_inputs` for the exact scenario keys.
Provide a value per row in the attached ScenarioList. If missing values should
stop recruitment, add that rule explicitly. A nonmatching column alone
does not screen someone out.

For a `DontDisplaySurvey` limit, read the counter before showing any
questions. When every counter tests only immutable contact columns for
equality to nonempty values, an end-of-survey question skip can still
count. Inspect `data.completion_quotas[].contact_inputs` and supply exact
scenario keys. Trace the skip to `question_exit_record` and the ordinary
finish to `question`. They can share a step when there is no explicit
final stop. If you build this design in EDSL, place a separate guarded
record after an explicit stop and target it from the skip. Test a
matching row, a blank row and a fresh visit after closure on both paths.
Only ordinary completion should reach the final Flow redirect.

An automatic quota can refer to a field with no assignment in Survey Flow. Inspect `data.completion_quotas[].contact_inputs` for each affected counter. For example, a check for `region == 'East'` can read the exact `region` column from a ScenarioList. A missing column reads as empty text and cannot satisfy that equality. An old quota may refer to a deleted field. Confirm the source of each column before supplying values. Rehearse a matching row, a missing value and a second matching row after the quota fills. If the condition also requires a submitted answer, the check waits for that answer.

If a quota also requires a later completion flag, check it only when that
flag is written. A timed screen before that point should leave the counter
unchanged when the source excludes the screen from quota counts.
