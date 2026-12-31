"""Batch execution honors replay order and never submits superseded assignments."""

import json

import pytest

from edsl import Agent, QuestionMultipleChoice
from edsl.workflows import (
    ExecutionPlan,
    Workflow,
    WorkflowExperiment,
    first_matching_answer,
    human,
    llm,
    role,
    scripted,
)
from edsl.workflows.definition import Quorum
from edsl.workflows.store import SQLiteWorkflowStore


def experiment(executor, *, quorum=False):
    workflow = Workflow("Early completion")
    question = QuestionMultipleChoice(
        question_name="decision",
        question_text="Buy or pass",
        question_options=["Buy", "Pass"],
    )
    workflow.step(
        "offer",
        question.to_survey(),
        assigned_to=role("buyer"),
        completion=Quorum(2) if quorum else first_matching_answer("decision", "Buy"),
    )
    return WorkflowExperiment(
        workflow.compile(),
        [],
        [Agent(name=n, traits={"role": "buyer"}) for n in ["a", "b", "c"]],
        ExecutionPlan().bind(role("buyer"), executor),
    )


def completed(output):
    store = SQLiteWorkflowStore(output / "workflow.sqlite")
    return store, [i for i in store.items("experiment") if i["status"] == "completed"]


@pytest.mark.parametrize("quorum", [False, True])
def test_replay_uses_supplied_order_and_does_not_require_superseded_answers(
    tmp_path, quorum
):
    people = ["c", "b"] if quorum else ["c"]
    replies = [
        {"step": "offer", "participant": n, "answers": {"decision": "Buy"}}
        for n in people
    ]
    output = tmp_path / "run"
    result = experiment(human(), quorum=quorum).run(output, responses=replies)
    assert result["status"] == "completed" and result["completed_items"] == len(people)
    store, items = completed(output)
    assert {i["participant_id"] for i in items} == set(people)
    assert all(
        i["status"] == "superseded"
        for i in store.items("experiment")
        if i["participant_id"] not in people
    )
    assert not (output / "model-calls.jsonl").exists()


def test_scripted_runner_does_not_start_superseded_work(tmp_path):
    output = tmp_path / "run"
    result = experiment(scripted(answers={"decision": "Buy"})).run(output)
    store, items = completed(output)
    assert result["status"] == "completed" and len(items) == 1
    assert len(store.rows("SELECT * FROM workflow_attempts")) == 1
    assert len(store.rows("SELECT * FROM workflow_submissions")) == 1


def test_llm_batch_archives_but_does_not_submit_superseded_results(
    tmp_path, monkeypatch
):
    from edsl.jobs import Jobs

    original = Jobs.run

    def reverse(job, **kwargs):
        results = original(job, **kwargs)
        results.data.reverse()
        return results

    monkeypatch.setattr(Jobs, "run", reverse)
    output = tmp_path / "run"
    result = experiment(
        llm(model="test", service="test", parameters={"canned_response": "Buy"})
    ).run(output)
    store, items = completed(output)
    assert result["status"] == "completed" and len(items) == 1
    calls = [
        json.loads(s) for s in (output / "model-calls.jsonl").read_text().splitlines()
    ]
    assert len(calls) == 3 and calls[0]["participant"] == items[0]["participant_id"]
    assert [c.get("disposition") for c in calls[1:]] == ["superseded", "superseded"]
    assert len(store.rows("SELECT * FROM workflow_submissions")) == 1
    attempts = store.rows("SELECT * FROM workflow_attempts")
    assert sorted(a["status"] for a in attempts) == [
        "abandoned",
        "abandoned",
        "succeeded",
    ]
    receipt = json.loads(
        (output / "inference-batches.jsonl").read_text().splitlines()[-1]
    )
    assert receipt["superseded_results"] == 2
