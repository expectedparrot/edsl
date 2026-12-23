"""A host journal uses one clock for timestamps, deadlines and worker leases."""

from datetime import datetime, timedelta, timezone

import pytest

from edsl import Agent, QuestionNumerical
from edsl.workflows import Workflow
from edsl.workflows.coordinator import WorkflowCoordinator
from edsl.workflows.store import SQLiteWorkflowStore


class HostClockStore(SQLiteWorkflowStore):
    def __init__(self, path, when):
        self.current = when
        super().__init__(path)

    def now(self):
        return self.current.isoformat()


def launch(store, *, seconds=10, release=False):
    workflow = Workflow("Host clock")
    survey = QuestionNumerical(
        question_name="number", question_text="Enter a number.", min_value=0
    ).to_survey()
    first = workflow.step(
        "first",
        survey,
        metadata={"deadline": {"version": 1, "seconds": seconds, "on_expiry": "skip"}},
    )
    if release:
        workflow.step(
            "later",
            survey,
            after_settled=first,
            metadata={
                "not_before": {"version": 1, "seconds": 20, "anchor_step": "first"}
            },
        )
    coordinator = WorkflowCoordinator(workflow.compile(), store)
    run = coordinator.launch([Agent(name="a")])
    return coordinator, run


def test_host_clocks_are_independent_and_cover_deadlines_releases_and_events(
    tmp_path, monkeypatch
):
    def forbidden():
        raise AssertionError("Host store used application-server time")

    monkeypatch.setattr("edsl.workflows.store._now", forbidden)
    first = HostClockStore(
        tmp_path / "first.sqlite", datetime(2035, 1, 1, tzinfo=timezone.utc)
    )
    second = HostClockStore(
        tmp_path / "second.sqlite", datetime(2040, 1, 1, tzinfo=timezone.utc)
    )
    coordinator, run = launch(first, release=True)
    _, other_run = launch(second)
    item = next(i for i in first.items(run) if i["step_name"] == "first")
    other_item = second.items(other_run)[0]
    due = first.current + timedelta(seconds=10)
    assert first.deadline(item["id"])["due_at"] == due.isoformat()
    assert second.deadline(other_item["id"])["due_at"].startswith("2040-")
    assert all(
        e["created_at"] == first.now()
        for e in first.rows(
            "SELECT * FROM workflow_events WHERE instance_id = ? ORDER BY sequence",
            (run,),
        )
    )

    first.current = due
    # The acceptance check works even if no timer worker has run yet.
    with pytest.raises(ValueError, match="deadline has expired"):
        coordinator.submit(item["id"], {"number": 3}, idempotency_key="late")
    assert coordinator.advance_time(run)
    assert first.item(item["id"])["completed_at"] == first.now()
    assert first.deadline_action(item["id"]) == "skip"
    assert len(first.waiting_releases(run)) == 1
    assert not first.waiting_releases(run, due=True)
    first.current += timedelta(seconds=20)
    assert coordinator.advance_time(run)
    later = next(i for i in first.items(run) if i["step_name"] == "later")
    coordinator.submit(later["id"], {"number": 5}, idempotency_key="later")
    assert first.instance_status(run) == "completed"
    assert (
        first.rows(
            "SELECT * FROM workflow_events WHERE instance_id = ? ORDER BY sequence",
            (run,),
        )[-1]["created_at"]
        == first.now()
    )
    assert second.item(other_item["id"])["status"] == "ready"


def test_host_clock_controls_attempt_leases_and_recovery(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "edsl.workflows.store._now", lambda: "1900-01-01T00:00:00+00:00"
    )
    store = HostClockStore(
        tmp_path / "leases.sqlite", datetime(2035, 1, 1, tzinfo=timezone.utc)
    )
    coordinator, run = launch(store, seconds=100)
    item = store.items(run)[0]
    attempt = store.start_attempt(item["id"], lease_seconds=5)
    assert attempt["lease_expires_at"] == store.current + timedelta(seconds=5)
    assert store.attempts(item["id"])[0]["started_at"] == store.now()
    store.current += timedelta(seconds=4)
    assert store.recover_items(run, max_attempts=3) == []
    store.current += timedelta(seconds=1)
    assert store.recover_items(run, max_attempts=3) == [item["id"]]
    assert store.attempts(item["id"])[0]["finished_at"] == store.now()
    new = store.start_attempt(item["id"], lease_seconds=5)
    coordinator.submit(
        item["id"], {"number": 4}, idempotency_key="answer", attempt_id=new["id"]
    )
    assert store.instance_status(run) == "completed"
    assert store.attempts(item["id"])[1]["finished_at"] == store.now()
