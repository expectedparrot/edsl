# Route on a score and stop before the completion redirect

A quiz asks two questions with shuffled options. Give one point for each
correct answer. Participants scoring two see a follow-up. Others see the
end screen and must never reach the completion URL.

When importing a quiz, inspect the feedback prompt as well as the route.
A direct `${gr://SC_a/Score}` on a later page of the same fixed block
can become a sum in the prompt, with no separate field in `data.score_fields`.
Try every correct answer, one wrong answer and a skipped answer. A literal
`${gr://` in the rendered page means the score still needs review.

For a shuffled quiz with retries, use a full shuffle of the same blocks on
every attempt. Put the score write immediately after each shuffle. Keep
the graded questions required and use one category and one field for all
attempts. In `data.score_visits`, match `visit_flow_id` to the shuffle and
`score_inputs` to the current attempt. On a retry, `condition_question`
records entry and `previous_score` identifies the total to keep if skipped.
Check that a failed attempt followed by success replaces the score, that
immediate success survives skipped retries, and that each feedback page
quotes the latest completed score. Subsets and changes to the graded pool
need review.

Use stable answer values to score the quiz. Put the early stop on its own
compute question so Humanize can select the right destination. A visible
choice may be unanswered. A full shuffle leaves every option visible when
the question is presented. A subset can omit an option.

```python
from edsl import Survey, QuestionMultipleChoice, QuestionFreeText
from edsl.questions import QuestionCompute
from edsl.coop.coop_humanize_schema import validate_humanize_schema

questions = [
    QuestionMultipleChoice("animal", "Which is a bird?", ["Robin", "Rabbit"]),
    QuestionMultipleChoice("fruit", "Which is a citrus fruit?", ["Apple", "Lime"]),
    QuestionCompute(question_name="points", question_text=(
        "{{ (1 if animal.answer == 'Robin' else 0) + (1 if fruit.answer == 'Lime' else 0) }}"
    )),
    QuestionCompute(question_name="screen", question_text="Screened", result_type="text"),
    QuestionFreeText("reason", "How did you choose?"),
]
study = Survey(questions, questions_to_randomize=["animal", "fruit"])
study.add_skip_rule("screen", "{{ points.answer }} >= 2")
study.add_stop_rule("screen", "{{ screen.answer }} == 'Screened'")
schema = {"survey": {"completion_redirects": {
    "default_url": "https://example.org/complete",
    "by_question": {"screen": None},
}}}
validate_humanize_schema(study, schema)
study.git.save("quiz.ep", sync_coop=False)
```

Reopen and rehearse all four combinations. Also check both destinations
in the browser before inviting people. A local stop test only establishes
whether the follow-up is reachable.

```python
from edsl import Survey
from edsl.surveys.base import EndOfSurvey

quiz = Survey.git.load("quiz.ep", sync_coop=False)
for animal in quiz["animal"].question_options:
    for fruit in quiz["fruit"].question_options:
        ctx = {"animal": {"answer": animal}, "fruit": {"answer": fruit}}
        points = quiz["points"].answer_question_directly(ctx)["answer"]
        assert points == int(animal == "Robin") + int(fruit == "Lime")
        target = quiz.next_question("points", {"points.answer": points})
        assert target.question_name == ("reason" if points == 2 else "screen")
        if points < 2:
            assert quiz.next_question("screen", {"screen.answer": "Screened"}) == EndOfSurvey
```

For `ep surveys import-qsf`, read `data.score_fields` for each flow step's
mapping from original score field to compute question. Use the mapped name
in rules, including for names with spaces and hyphens. Check
`data.redirects_to_review` for advanced exits whose destination is missing.
The importer disables the survey redirect on those paths. Confirm the
intended URL or end screen with the study owner before launch.
