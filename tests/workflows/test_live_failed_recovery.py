"""Explicit recovery retries unaccepted AI answers without changing prior work."""

import pytest

from edsl import Agent, QuestionMultipleChoice
from edsl.jobs import Jobs
from edsl.workflows import Workflow, WorkflowExperiment, ExecutionPlan, human, llm, role
from edsl.workflows.live import LiveWorkflow
from test_deadlines import clock, experiment as timed_experiment


def experiment():
    w = Workflow("Feedback recovery")
    w.step(
        "feedback",
        QuestionMultipleChoice(
            question_name="ack",
            question_text="Read the feedback and continue.",
            question_options=["Continue"],
        ).to_survey(),
    )
    return WorkflowExperiment(
        w.compile(),
        [],
        [
            Agent(name="human", traits={"role": "human"}),
            Agent(
                name="ai", traits={"role": "ai"}, instruction="Act as a participant."
            ),
        ],
        ExecutionPlan()
        .bind(role("human"), human())
        .bind(
            role("ai"),
            llm(
                model="test", service="test", parameters={"canned_response": "Continue"}
            ),
        ),
    )


def fail(*args, **kwargs):
    raise ValueError("invalid provider answer")


def test_explicit_retry_preserves_human_answer_and_records_corrective_prompt(
    tmp_path, monkeypatch
):
    exp = experiment()
    original = exp.to_dict()
    run = LiveWorkflow(exp, tmp_path)
    human_item = run.snapshot("human")["items"][0]
    run.submit("human", human_item["id"], {"ack": "Continue"})
    jobs_run = Jobs.run
    monkeypatch.setattr(Jobs, "run", fail)
    with pytest.raises(ValueError, match="invalid provider"):
        run.advance_automatic()
    run.close()
    # Ordinary resume does not silently override an explicitly failed item.
    run = LiveWorkflow(exp, tmp_path, resume=True)
    assert run.store.instance_status(run.instance_id) == "failed"
    run.close()
    monkeypatch.setattr(Jobs, "run", jobs_run)
    run = LiveWorkflow(exp, tmp_path, resume=True, retry_failed=True)
    try:
        assert run.advance_automatic()
        assert run.store.instance_status(run.instance_id) == "completed"
        assert run.store.submission_intent(human_item["id"])["answers"] == {
            "ack": "Continue"
        }
        assert exp.to_dict() == original
        import json

        result = json.loads(next((tmp_path / "results").glob("*.json")).read_text())
        assert "previous execution attempt failed" in json.dumps(
            result["data"][0]["prompt"]
        )
        completed = run.store.items(run.instance_id)[0]["id"]
        with pytest.raises(ValueError, match="Only failed"):
            run.store.retry_failed_items(run.instance_id, [completed])
    finally:
        run.close()


def test_failed_retry_stops_at_three_attempts(tmp_path, monkeypatch):
    exp = experiment()
    monkeypatch.setattr(Jobs, "run", fail)
    for attempt in range(3):
        run = LiveWorkflow(exp, tmp_path, resume=attempt > 0, retry_failed=attempt > 0)
        with pytest.raises(ValueError, match="invalid provider"):
            run.advance_automatic()
        run.close()
    with pytest.raises(ValueError, match="Retry attempts exhausted"):
        LiveWorkflow(exp, tmp_path, resume=True, retry_failed=True)


def test_retry_does_not_extend_expired_deadline(tmp_path, clock, monkeypatch):
    exp = timed_experiment(ai=True, action="answer")
    monkeypatch.setattr(Jobs, "run", fail)
    run = LiveWorkflow(exp, tmp_path)
    due = run.store.deadline(
        run.store.items(run.instance_id, step_name="timed")[0]["id"]
    )
    with pytest.raises(ValueError, match="invalid provider"):
        run.advance_automatic()
    run.close()
    clock(10)
    run = LiveWorkflow(exp, tmp_path, resume=True, retry_failed=True)
    try:
        for item in run.store.items(run.instance_id, step_name="timed"):
            assert item["status"] == "completed"
            assert run.store.deadline(item["id"])["due_at"] == due["due_at"]
            assert run.store.deadline_action(item["id"]) is not None
    finally:
        run.close()


class InvalidModelResults(list):
    def __init__(self):
        from types import SimpleNamespace

        super().__init__([SimpleNamespace(answer={"number": None})])

    def to_dict(self):
        return {"data": [{"answer": self[0].answer}]}


@pytest.mark.parametrize("expiry", ["answer", "skip"])
def test_invalid_timed_ai_answers_do_not_block_peers_or_clock(
    tmp_path, clock, monkeypatch, expiry
):
    exp = timed_experiment(ai=True, action=expiry)
    run = LiveWorkflow(exp, tmp_path)
    monkeypatch.setattr(Jobs, "run", lambda *a, **k: InvalidModelResults())
    ai = run.snapshot("a")["items"][0]
    peer = run.snapshot("b")["items"][0]
    due = ai["deadline"]["due_at"]
    for _ in range(3):
        with pytest.raises(ValueError):
            run.advance_automatic()
        assert run.store.instance_status(run.instance_id) == "running"
        assert run.store.submission_intent(ai["id"]) is None
        assert run.snapshot("b")["items"][0]["id"] == peer["id"]
    assert len(run.store.attempts(ai["id"])) == 3
    assert all(
        a["error_kind"] == "invalid_answer" for a in run.store.attempts(ai["id"])
    )
    assert run.advance_automatic() is False  # budget exhausted; await timeout
    run.submit("b", peer["id"], {"number": 5})
    run.close()
    # Restart must neither fail the group nor restart the retry budget/clock.
    run = LiveWorkflow(exp, tmp_path, resume=True)
    try:
        assert run.store.instance_status(run.instance_id) == "running"
        assert run.advance_automatic() is False
        assert run.store.deadline(ai["id"])["due_at"] == due
        clock(10)
        assert run.snapshot("a")["items"][0]["step"] == "feedback"
        assert run.store.deadline_action(ai["id"]) is not None
        assert run.store.item_answers(peer["id"]) == {"number": 5}
        if expiry == "answer":
            assert run.store.item_answers(ai["id"]) == {"number": 0}
        else:
            assert run.store.item(ai["id"])["status"] == "skipped"
    finally:
        run.close()


def test_invalid_timed_ai_answer_can_retry_successfully(tmp_path, clock, monkeypatch):
    run = LiveWorkflow(timed_experiment(ai=True, action="answer"), tmp_path)
    jobs_run = Jobs.run
    ai = run.snapshot("a")["items"][0]
    monkeypatch.setattr(Jobs, "run", lambda *a, **k: InvalidModelResults())
    try:
        with pytest.raises(ValueError):
            run.advance_automatic()
        monkeypatch.setattr(Jobs, "run", jobs_run)
        assert run.advance_automatic()
        assert run.store.item_answers(ai["id"]) == {"number": 7}
        assert run.store.deadline_action(ai["id"]) is None
        assert len(run.store.attempts(ai["id"])) == 2
    finally:
        run.close()


def test_contract_rejection_keeps_original_deadline(tmp_path, clock):
    exp = timed_experiment(ai=True)
    exp.workflow.step("timed").metadata["response_contracts"] = [
        {"type": "answer_key", "answers": {"number": 5}, "feedback": {}}
    ]
    run = LiveWorkflow(exp, tmp_path)
    try:
        item = run.snapshot("a")["items"][0]
        with pytest.raises(ValueError, match="Try number"):
            run.advance_automatic()
        assert run.store.attempts(item["id"])[0]["error_kind"] == "invalid_answer"
        assert run.store.submission_intent(item["id"]) is None
        assert run.snapshot("a")["items"][0]["deadline"] == item["deadline"]
        assert run.store.instance_status(run.instance_id) == "running"
    finally:
        run.close()
