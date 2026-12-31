# Keep the original score when a later rule changes it

Ask a quiz question only when the participant wants to play. Shuffle the
choices. Award two points for a correct answer and zero for a skipped or
incorrect answer. Let participants withhold their result. Show a follow-up
only for a reported score of two.

Record the first score before applying the reporting rule. Use a second
compute question to select the value that later questions see. Both values
are text because the replacement can be `NA`. This design retains the
original answers and score. Do not use it to promise erasure.

```python
from edsl import Survey, QuestionMultipleChoice, QuestionFreeText
from edsl.questions import QuestionCompute

survey = Survey([
    QuestionMultipleChoice("play", "Try a quiz?", ["Yes", "No"]),
    QuestionMultipleChoice("bird", "Which is a bird?", ["Robin", "Rabbit"]),
    QuestionCompute(question_name="points", result_type="text",
                    question_text="{{ 2 if bird is defined and bird.answer == 'Robin' else 0 }}"),
    QuestionMultipleChoice("share", "Report the result?", ["Yes", "No"]),
    QuestionCompute(question_name="reported", result_type="text",
                    question_text="{{ 'NA' if share.answer == 'No' else points.answer }}"),
    QuestionFreeText("explain", "How did you choose?"),
], questions_to_randomize=["bird"])
survey.add_skip_rule("bird", "{{ play.answer }} != 'Yes'")
survey.add_skip_rule("explain", "{{ reported.answer }} != '2'")
survey.git.save("scores.ep", sync_coop=False)
```

Reopen the survey. Check the two decisions separately, including the
case where the question never appeared. Score by answer label so either
option order gives the same result.

```python
from edsl import Survey
from edsl.surveys.base import EndOfSurvey

saved = Survey.git.load("scores.ep", sync_coop=False)
for answer, expected in [(None, "0"), ("Rabbit", "0"), ("Robin", "2")]:
    play = "Yes" if answer else "No"
    first = saved.next_question("play", {"play.answer": play})
    assert first.question_name == ("bird" if answer else "points")
    ctx = {"bird": {"answer": answer}} if answer else {}
    points = saved["points"].answer_question_directly(ctx)["answer"]
    assert points == expected
    for share in ["Yes", "No"]:
        ctx.update(points={"answer": points}, share={"answer": share})
        result = saved["reported"].answer_question_directly(ctx)["answer"]
        assert result == (expected if share == "Yes" else "NA")
        target = saved.next_question("reported", {"reported.answer": result})
        if share == "Yes" and expected == "2":
            assert target.question_name == "explain"
        else:
            assert target == EndOfSurvey
```

After `ep surveys import-qsf`, use `data.score_fields` to find the first
compute name by source field. Follow `data.score_replacements` in flow order.
Each entry names a branch marker and the new compute question. Check that
a skipped branch forwards the previous value. For a recalculation, include
only grades available at that point. Review unresolved conditions and
unmapped grading settings before fielding.
