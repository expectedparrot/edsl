# End a human interview without recording a response

Ask whether the visitor used the shop. End the interview for noncustomers
without saving their response. Keep the review from a customer.

Only enable this setting when the study calls for **discarding** the entire
attempt. For a retained screen-out, omit `discard_on_exit`. The flag alone
records the disposition. A shared quota needs a separate read before the
stop and a record step on the qualifying path.

## Build and rehearse

Save the survey and its Humanize settings together. The marker must be a
dedicated text compute question that returns the literal `Screened` or
`QuotaMet`. Use the same value in the stop rule. The participant cannot
supply this answer.

```python
import json
from pathlib import Path
from edsl import QuestionCompute, QuestionFreeText, QuestionMultipleChoice, Survey
from edsl.coop.coop_humanize_schema import validate_humanize_schema
from edsl.surveys import EndOfSurvey

survey = Survey([
    QuestionMultipleChoice(question_name="visited", question_text="Did you visit?",
                           question_options=["Yes", "No"]),
    QuestionCompute(question_name="screen", result_type="text", question_text="Screened"),
    QuestionFreeText(question_name="review", question_text="How was your visit?"),
])
survey.add_skip_rule("screen", "{{ visited.answer }} != 'No'")
survey.add_stop_rule("screen", "{{ screen.answer }} == 'Screened'")
settings = {"survey": {
    "discard_on_exit": ["screen"],
    "completion_messages": {"by_question": {
        "screen": "Thanks for your interest. This study is for customers."
    }},
}}
survey.git.save("visits.ep", sync_coop=False)
Path("visits.json").write_text(json.dumps(settings))
saved = Survey.git.load("visits.ep", sync_coop=False)
validate_humanize_schema(saved, settings)
assert saved.next_question("visited", {"visited.answer": "Yes"}).question_name == "review"
marker = saved.next_question("visited", {"visited.answer": "No"})
assert marker.question_name == "screen"
assert saved.next_question("screen", {"screen.answer": "Screened"}) == EndOfSurvey
```

```sh
ep humanize schema validate --survey visits.ep --schema visits.json
```

Test both routes before deployment. Coopr stores in-progress answers while
the interview is live. On the selected exit it removes that attempt and
dependent answer rows in one transaction. It sends no submission callbacks.
A discarded attempt has no saved response or resumable receipt. A browser
can still follow a static redirect. A stored completion message needs a
retained response. External services, previously exported partial responses
and earlier shared-state writes have their own lifetimes.

For a one-time browser notice, set plain text for the specific marker in
`completion_messages.by_question`. Do not rely on the default message.
A redirect takes precedence. Check that a refresh shows the generic notice,
and verify that only the eligible route created a saved submission.

For a quota screen, see completion quotas (`ep skills show edsl-shared-state --reference references/completion-quotas.md`).
Verify the count stays unchanged on the discarded path. Model interviews
still return results for both paths. Use those results to check the routing.
