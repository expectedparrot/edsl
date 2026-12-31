"""Absolute deadlines survive recovery and cannot misattribute automatic actions."""

from datetime import datetime, timedelta, timezone
import threading
import time

import pytest

from edsl import Agent, QuestionMultipleChoice, QuestionNumerical
from edsl.workflows import (
    ExecutionPlan,
    ParticipantHistory,
    Workflow,
    WorkflowExperiment,
    human,
    llm,
    role,
)
from edsl.workflows.live import LiveWorkflow
from edsl.workflows.store import SQLiteWorkflowStore


@pytest.fixture
def clock(monkeypatch):
    current = [datetime(2026, 12, 7, tzinfo=timezone.utc)]
    monkeypatch.setattr("edsl.workflows.store._now", lambda: current[0].isoformat())

    def advance(seconds):
        current[0] += timedelta(seconds=seconds)

    return advance


def experiment(*, seconds=10, action="skip", anchor=False, ai=False, config=None):
    w = Workflow("Durable time limits")
    q = QuestionNumerical(
        question_name="number",
        question_text="Enter a number from 0 to 10.",
        min_value=0,
        max_value=10,
    ).to_survey()
    ready = None
    if anchor:
        ready = w.step(
            "ready",
            QuestionMultipleChoice(
                question_name="ready",
                question_text="Ready to start?",
                question_options=["Ready"],
            ).to_survey(),
        )
    deadline = {"version": 1, "seconds": seconds, "on_expiry": action}
    if action == "answer":
        deadline["answers"] = {"number": 0}
    if anchor:
        deadline["anchor_step"] = "ready"
    timed = w.step(
        "timed",
        q,
        after=ready,
        metadata={"deadline": config if config is not None else deadline},
    )
    w.step(
        "feedback",
        QuestionMultipleChoice(
            question_name="ack",
            question_text="The timed task has ended.",
            question_options=["Continue"],
        ).to_survey(),
        after_settled=timed,
        participant_history=[ParticipantHistory("timed", ("number",))],
    )
    return WorkflowExperiment(
        w.compile(),
        [],
        [
            Agent(name="a", traits={"role": "ai" if ai else "human"}),
            Agent(name="b", traits={"role": "human"}),
        ],
        ExecutionPlan()
        .bind(role("human"), human())
        .bind(
            role("ai"),
            llm(model="test", service="test", parameters={"canned_response": "7"}),
        ),
    )


def active(run, name):
    return run.snapshot(name)["items"][0]


def recorded(run, step, name):
    return SQLiteWorkflowStore.read_recorded_item(
        run.root / "workflow.sqlite", run.instance_id, step, name
    )


def test_shared_deadline_refresh_restart_and_late_acceptance(tmp_path, clock):
    exp = experiment()
    run = LiveWorkflow(exp, tmp_path)
    a, b = active(run, "a"), active(run, "b")
    assert a["deadline"] == b["deadline"]
    clock(9.999)
    run.submit("a", a["id"], {"number": 7})
    run.close()
    run = LiveWorkflow(exp, tmp_path, resume=True)
    try:
        assert active(run, "b")["deadline"] == b["deadline"]
        clock(0.001)
        # Reject at acceptance even before the host processes due items.
        with pytest.raises(ValueError, match="deadline has expired"):
            run.coordinator.submit(b["id"], {"number": 3}, idempotency_key="late")
        assert run.store.submission_intent(b["id"]) is None
        run.submit("a", a["id"], {"number": 7})  # accepted retry remains valid
        assert recorded(run, "timed", "b")["status"] == "skipped"
        assert recorded(run, "timed", "b")["answers"] is None
        assert recorded(run, "timed", "a")["deadline"]["expiry_action"] is None
        assert active(run, "a")["step"] == "feedback"
        assert "Your answer: 7" in active(run, "a")["questions"][0]["question_text"]
    finally:
        run.close()


def test_fallback_is_idempotent_and_labeled_in_history_and_export(tmp_path, clock):
    exp = experiment(action="answer")
    run = LiveWorkflow(exp, tmp_path)
    ids = [active(run, name)["id"] for name in ["a", "b"]]
    clock(10)
    try:
        assert run.coordinator.advance_time(run.instance_id)
        assert not run.coordinator.advance_time(run.instance_id)
        run._open_ready()
        for name in ["a", "b"]:
            saved = recorded(run, "timed", name)
            assert saved["answers"] == {"number": 0}
            assert saved["response_source"] == "timeout"
            assert saved["deadline"]["expiry_action"] == "answer"
            text = active(run, name)["questions"][0]["question_text"]
            assert "Automatic timeout answer: 0" in text
            assert "Your answer: 0" not in text
        assert len(run.store.rows("SELECT * FROM workflow_deadline_actions")) == 2
        with pytest.raises(ValueError, match="different content"):
            run.submit("a", ids[0], {"number": 9})
    finally:
        run.close()
    run = LiveWorkflow(exp, tmp_path, resume=True)
    try:
        assert recorded(run, "timed", "a")["response_source"] == "timeout"
        assert len(run.store.rows("SELECT * FROM workflow_deadline_actions")) == 2
    finally:
        run.close()


def test_anchor_starts_when_everyone_is_ready_and_downtime_does_not_reset(
    tmp_path, clock
):
    exp = experiment(anchor=True)
    run = LiveWorkflow(exp, tmp_path)
    run.submit("a", active(run, "a")["id"], {"ready": "Ready"})
    clock(100)
    assert not run.snapshot("a")["items"]
    run.submit("b", active(run, "b")["id"], {"ready": "Ready"})
    due = active(run, "a")["deadline"]["due_at"]
    assert due == "2026-12-07T00:01:50+00:00"
    run.close()
    clock(20)
    run = LiveWorkflow(exp, tmp_path, resume=True)
    try:
        assert active(run, "a")["step"] == "feedback"
        assert recorded(run, "timed", "a")["deadline"]["due_at"] == due
        assert recorded(run, "timed", "b")["status"] == "skipped"
    finally:
        run.close()


def test_accepted_intent_recovers_after_deadline_without_default(
    tmp_path, clock, monkeypatch
):
    exp = experiment(action="answer")
    run = LiveWorkflow(exp, tmp_path)
    work = active(run, "a")
    monkeypatch.setattr(
        run.coordinator,
        "_commit_submission",
        lambda item: (_ for _ in ()).throw(RuntimeError("crash")),
    )
    with pytest.raises(RuntimeError, match="crash"):
        run.submit("a", work["id"], {"number": 8})
    assert run.store.item(work["id"])["status"] == "committing"
    run.close()
    clock(20)
    run = LiveWorkflow(exp, tmp_path, resume=True)
    try:
        assert recorded(run, "timed", "a")["answers"] == {"number": 8}
        assert "response_source" not in recorded(run, "timed", "a")
        assert recorded(run, "timed", "b")["response_source"] == "timeout"
    finally:
        run.close()


def test_clock_expires_while_model_is_blocked_and_discards_late_answer(
    tmp_path, clock, monkeypatch
):
    from edsl.jobs import Jobs

    entered, release = threading.Event(), threading.Event()
    original = Jobs.run

    def blocked(self, *args, **kwargs):
        entered.set()
        assert release.wait(5)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Jobs, "run", blocked)
    run = LiveWorkflow(experiment(ai=True, action="answer"), tmp_path)
    work = next(
        i
        for i in run.store.items(run.instance_id, step_name="timed")
        if i["participant_id"] == "a"
    )
    run.start()
    try:
        assert entered.wait(3)
        clock(11)
        until = time.monotonic() + 3
        while (
            run.store.deadline_action(work["id"]) is None and time.monotonic() < until
        ):
            time.sleep(0.02)
        assert run.store.deadline_action(work["id"]) == "answer"
        # Stop the worker from beginning the next task once the request returns.
        run.stop.set()
        release.set()
        run.worker.join(5)
        assert not run.worker.is_alive()
        assert recorded(run, "timed", "a")["answers"] == {"number": 0}
        assert run.store.attempts(work["id"])[0]["status"] == "abandoned"
    finally:
        release.set()
        run.close()


@pytest.mark.parametrize(
    "config",
    [
        {},
        {"version": 1, "seconds": True},
        {"version": True, "seconds": 1},
        {"version": 1, "seconds": 0},
        {"version": 1, "seconds": -1},
        {"version": 1, "seconds": float("inf")},
        {"version": 1, "seconds": 86401},
        {"version": 1, "seconds": 2, "extra": 1},
        {"version": 1, "seconds": 2, "on_expiry": "other"},
        {"version": 1, "seconds": 2, "anchor_step": "missing"},
        {"version": 1, "seconds": 2, "anchor_step": "timed"},
        {"version": 1, "seconds": 2, "on_expiry": "answer"},
        {"version": 1, "seconds": 2, "on_expiry": "answer", "answers": {"extra": 1}},
        {"version": 1, "seconds": 2, "answers": {"number": 0}},
    ],
)
def test_invalid_deadline_rejected_before_creating_run(tmp_path, config):
    with pytest.raises((ValueError, TypeError)):
        LiveWorkflow(experiment(config=config), tmp_path / "run")
    assert not (tmp_path / "run").exists()


def test_invalid_fallback_answer_rejected_before_creating_run(tmp_path):
    with pytest.raises(ValueError, match="constraints"):
        LiveWorkflow(
            experiment(
                config={
                    "version": 1,
                    "seconds": 2,
                    "on_expiry": "answer",
                    "answers": {"number": 99},
                }
            ),
            tmp_path / "run",
        )
    assert not (tmp_path / "run").exists()


def test_expired_chain_skips_without_renewing_anchored_budget(tmp_path, clock):
    from copy import deepcopy

    data = experiment(anchor=True).to_dict()
    timed = data["workflow"]["steps"][1]
    second = deepcopy(timed)
    second.update(name="second", after=[], settled_after=["timed"])
    data["workflow"]["steps"].insert(2, second)
    data["workflow"]["steps"][3]["settled_after"] = ["second"]
    run = LiveWorkflow(WorkflowExperiment.from_dict(data), tmp_path)
    try:
        for name in ["a", "b"]:
            run.submit(name, active(run, name)["id"], {"ready": "Ready"})
        original = active(run, "a")["deadline"]
        clock(10)
        assert active(run, "a")["step"] == "feedback"
        for step in ["timed", "second"]:
            for name in ["a", "b"]:
                entry = recorded(run, step, name)
                assert entry["status"] == "skipped"
                assert entry["deadline"]["due_at"] == original["due_at"]
    finally:
        run.close()


def test_fallback_state_effect_recovers_without_duplicate_write(
    tmp_path, clock, monkeypatch
):
    from edsl.workflows.live_example import public_goods_experiment

    data = public_goods_experiment(players=2, rounds=1).to_dict()
    data["workflow"]["steps"][0].setdefault("metadata", {})["deadline"] = {
        "version": 1,
        "seconds": 10,
        "on_expiry": "answer",
        "answers": {"contribution": 3},
    }
    exp = WorkflowExperiment.from_dict(data)
    run = LiveWorkflow(exp, tmp_path)
    apply = run.backends["public-goods"].apply

    def lost_ack(operation):
        apply(operation)
        raise RuntimeError("lost ack")

    monkeypatch.setattr(run.backends["public-goods"], "apply", lost_ack)
    clock(10)
    with pytest.raises(RuntimeError, match="lost ack"):
        run.coordinator.advance_time(run.instance_id)
    run.close()
    run = LiveWorkflow(exp, tmp_path, resume=True)
    try:
        ledger = run.backends["public-goods"].snapshot("group-1/round-1").state["game"]
        assert ledger["total"] == 6
        assert ledger["contributions"] == {"group-1-player-1": 3, "group-1-player-2": 3}
        assert len(run.store.rows("SELECT * FROM workflow_deadline_actions")) == 2
    finally:
        run.close()


def test_non_live_hosts_reject_deadlines_before_execution(tmp_path):
    from edsl.workflows.simulation import WorkflowSimulation
    from edsl.workflows.delivery import DeliveryRequest, HumanizeDeliveryAdapter
    from unittest.mock import Mock

    exp = experiment()
    with pytest.raises(ValueError, match="LiveWorkflow"):
        exp.run(tmp_path / "batch")
    assert not (tmp_path / "batch").exists()
    run = LiveWorkflow(exp, tmp_path / "live")
    try:
        answerer = Mock()
        simulation = WorkflowSimulation(run.coordinator, run.agents, answerer)
        with pytest.raises(ValueError, match="LiveWorkflow"):
            simulation.run(run.instance_id)
        answerer.assert_not_called()
        coop = Mock()
        item = active(run, "a")
        with pytest.raises(ValueError, match="LiveWorkflow"):
            HumanizeDeliveryAdapter(run.coordinator, coop).deliver(
                DeliveryRequest("test", run.instance_id, item["id"], "timed", "a")
            )
        assert not coop.mock_calls
    finally:
        run.close()


def test_model_error_returning_after_expiry_preserves_timeout_outcome(
    tmp_path, clock, monkeypatch
):
    from edsl.jobs import Jobs

    def fails_after_deadline(self, *args, **kwargs):
        clock(11)
        raise RuntimeError("provider failed late")

    monkeypatch.setattr(Jobs, "run", fails_after_deadline)
    run = LiveWorkflow(experiment(ai=True, action="answer"), tmp_path)
    try:
        with pytest.raises(RuntimeError, match="provider failed late"):
            run.advance_automatic()
        assert recorded(run, "timed", "a")["response_source"] == "timeout"
        assert recorded(run, "timed", "a")["answers"] == {"number": 0}
        assert run.store.instance_status(run.instance_id) == "running"
        assert active(run, "b")["step"] == "feedback"
    finally:
        run.close()


def test_timeout_receipt_is_own_only_and_contains_no_hidden_answers(tmp_path, clock):
    run = LiveWorkflow(experiment(action="answer"), tmp_path)
    try:
        a = active(run, "a")
        run.submit("a", a["id"], {"number": 7})
        clock(10)
        assert run.snapshot("a")["timeout_summary"] == {}
        assert run.snapshot("b")["timeout_summary"] == {"answer": 1}
    finally:
        run.close()
