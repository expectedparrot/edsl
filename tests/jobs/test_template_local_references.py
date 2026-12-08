import pytest
from edsl import Agent, QuestionFreeText, QuestionMultipleChoice, Survey
from edsl.jobs.check_template_syntax import CheckTemplateSyntax
from edsl.jobs.exceptions import JobsCompatibilityError


def test_local_loop_references_are_not_missing_scenario_fields():
    q = QuestionFreeText(
        question_name="q",
        question_text="{% for item in scenario.items %}{{loop.index}} {{item.label}}{% endfor %}",
    )
    CheckTemplateSyntax(Survey([q])).check()


@pytest.mark.parametrize(
    "content",
    ["{{loop.index}}", "{% for item in scenario.items %}{{typo.field}}{% endfor %}"],
)
def test_unbound_references_are_still_rejected(content):
    q = QuestionFreeText(question_name="q", question_text=content)
    with pytest.raises(JobsCompatibilityError):
        CheckTemplateSyntax(Survey([q])).check()


def test_workflow_batch_multiple_choice_presentation_and_message_memory(tmp_path):
    from edsl.workflows import Workflow, WorkflowExperiment, ExecutionPlan, role, llm

    q = QuestionMultipleChoice(
        question_name="action",
        question_text="Choose.",
        question_options=["Opera", "Football"],
    )
    message = QuestionFreeText(question_name="message", question_text="Send a message.")
    survey = Survey([q, message])
    survey.add_targeted_memory("message", "action")
    w = Workflow("batch regression")
    w.step("commit", survey, assigned_to=role("player"))
    exp = WorkflowExperiment(
        w.compile(),
        [],
        [Agent(name="A", traits={"role": "player"})],
        ExecutionPlan().bind(
            role("player"), llm(model="test", parameters={"canned_response": "Opera"})
        ),
    )
    result = exp.run(tmp_path / "run")
    assert result["status"] == "completed"
    import json

    record = json.loads((tmp_path / "run/model-calls.jsonl").read_text())["result"]
    assert record["answer"]["action"] == "Opera"
    assert "Opera" in record["prompt"]["message_user_prompt"]["text"]
