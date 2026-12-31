"""The same choice/message survey must support both human forms and LLM recall."""

import pytest
from edsl import Agent, QuestionMultipleChoice, QuestionFreeText, Survey
from edsl.workflows import Workflow, WorkflowExperiment, ExecutionPlan, human, role
from edsl.workflows.live import LiveWorkflow, validate_browser_survey


def survey():
    obj = Survey(
        [
            QuestionMultipleChoice(
                question_name="action",
                question_text="Choose.",
                question_options=["Opera", "Football"],
            ),
            QuestionFreeText(
                question_name="message", question_text="Optional message."
            ),
        ]
    )
    obj.add_targeted_memory("message", "action")
    return obj


def test_human_form_keeps_model_memory_and_accepts_both_fields(tmp_path):
    obj = survey()
    before = obj.to_dict()
    validate_browser_survey(obj)
    assert obj.to_dict() == before
    workflow = Workflow("Commit with message")
    workflow.step("commit", obj, assigned_to=role("player"))
    exp = WorkflowExperiment(
        workflow.compile(),
        [],
        [Agent(name="A", traits={"role": "player"})],
        ExecutionPlan().bind(role("player"), human()),
    )
    run = LiveWorkflow(exp, tmp_path / "run")
    try:
        item = run.snapshot("A")["items"][0]
        assert [q["question_name"] for q in item["questions"]] == ["action", "message"]
        assert (
            run.experiment.workflow.step("commit").survey.to_dict()["memory_plan"][
                "data"
            ]
            == before["memory_plan"]["data"]
        )
        run.submit("A", item["id"], {"action": "Opera", "message": "Meet there."})
        assert run.store.instance_status(run.instance_id) == "completed"
    finally:
        run.close()


def test_memory_does_not_enable_dynamic_piping():
    obj = survey()
    obj.questions[1].question_text = "You chose {{ action.answer }}. Send a message."
    with pytest.raises(ValueError, match="piped follow-up"):
        validate_browser_survey(obj)


def test_forward_memory_rejected():
    data = survey().to_dict()
    data["memory_plan"]["data"] = {"action": {"prior_questions": ["message"]}}
    with pytest.raises(ValueError, match="earlier questions"):
        validate_browser_survey(Survey.from_dict(data))
