"""An affirmative response can close an inbox without a negative response doing so."""

import pytest

from edsl import Agent, QuestionMultipleChoice
from edsl.workflows import (
    Workflow,
    WorkflowCoordinator,
    HumanWorkflow,
    first_matching_answer,
    role,
)
from edsl.workflows.store import SQLiteWorkflowStore


def build(tmp_path):
    builder = Workflow("First acceptance")
    question = QuestionMultipleChoice(
        question_name="decision",
        question_text="Buy or pass",
        question_options=["Buy", "Pass"],
    )
    offer = builder.step(
        "offer",
        question.to_survey(),
        assigned_to=role("buyer"),
        completion=first_matching_answer("decision", "Buy"),
    )
    builder.step(
        "feedback", question.to_survey(), assigned_to=role("buyer"), after=offer
    )
    workflow = HumanWorkflow.from_dict(builder.compile().to_dict())
    coordinator = WorkflowCoordinator(
        workflow, SQLiteWorkflowStore(tmp_path / "run.sqlite")
    )
    instance = coordinator.launch(
        [Agent(name=name, traits={"role": "buyer"}) for name in ["a", "b", "c"]]
    )
    items = {
        i["participant_id"]: i
        for i in coordinator.store.items(instance, step_name="offer")
    }
    return coordinator, instance, items


def submit(c, item, answer):
    c.submit(item["id"], {"decision": answer}, idempotency_key=item["id"])


def test_pass_waits_and_accept_supersedes_only_uncommitted_items(tmp_path):
    c, instance, items = build(tmp_path)
    c.open(items["c"]["id"])
    submit(c, items["a"], "Pass")
    assert all(
        i["status"] == "blocked" for i in c.store.items(instance, step_name="feedback")
    )
    submit(c, items["b"], "Buy")
    assert {
        i["participant_id"]: i["status"]
        for i in c.store.items(instance, step_name="offer")
    } == {"a": "completed", "b": "completed", "c": "superseded"}
    assert all(
        i["status"] == "ready" for i in c.store.items(instance, step_name="feedback")
    )
    with pytest.raises(ValueError, match="cannot accept"):
        submit(c, items["c"], "Buy")
    assert c.store.submission_intent(items["c"]["id"]) is None
    submit(c, items["b"], "Buy")  # accepted retries remain idempotent


def test_all_passes_complete_without_a_matching_response(tmp_path):
    c, instance, items = build(tmp_path)
    for person in ["c", "a", "b"]:
        submit(c, items[person], "Pass")
    assert all(
        i["status"] == "completed" for i in c.store.items(instance, step_name="offer")
    )
    assert all(
        i["status"] == "ready" for i in c.store.items(instance, step_name="feedback")
    )


def test_already_committing_work_drains_before_successors_are_ready(tmp_path):
    c, instance, items = build(tmp_path)
    c.store.prepare_submission(
        items["c"]["id"],
        {"decision": "Pass"},
        items["c"]["id"],
        attempt_id=None,
        operations=(),
    )
    submit(c, items["a"], "Buy")
    assert c.store.item(items["b"]["id"])["status"] == "superseded"
    assert c.store.item(items["c"]["id"])["status"] == "committing"
    assert all(
        i["status"] == "blocked" for i in c.store.items(instance, step_name="feedback")
    )
    restored = WorkflowCoordinator.restore(instance, c.store)
    restored.recover(instance)
    assert all(
        i["status"] == "ready" for i in c.store.items(instance, step_name="feedback")
    )


def test_recovery_settles_matching_answers_after_restart_before_reevaluation(
    tmp_path, monkeypatch
):
    c, instance, items = build(tmp_path)
    monkeypatch.setattr(c, "reevaluate", lambda instance: None)
    submit(c, items["b"], "Buy")
    restored = WorkflowCoordinator.restore(instance, c.store)
    restored.recover(instance)
    assert c.store.item(items["a"]["id"])["status"] == "superseded"
    assert c.store.item(items["c"]["id"])["status"] == "superseded"
    assert all(
        i["status"] == "ready" for i in c.store.items(instance, step_name="feedback")
    )


def test_matching_completion_requires_a_question_in_the_survey():
    with pytest.raises(ValueError, match="question name"):
        first_matching_answer("", "Buy")
    builder = Workflow("Invalid")
    question = QuestionMultipleChoice(
        question_name="decision",
        question_text="Choose",
        question_options=["Buy", "Pass"],
    )
    with pytest.raises(ValueError, match="unknown question"):
        builder.step(
            "offer",
            question.to_survey(),
            completion=first_matching_answer("missing", "Buy"),
        )
