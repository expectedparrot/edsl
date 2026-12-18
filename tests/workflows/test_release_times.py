"""A serialized clock gate holds early finishers until a fixed absolute release."""

from copy import deepcopy

import pytest

from test_deadlines import active, clock, experiment, recorded
from edsl.workflows import WorkflowExperiment
from edsl.workflows.live import LiveWorkflow


def released(*, offset=5, deadline=True):
    data = experiment(anchor=True, action="answer").to_dict()
    step = data["workflow"]["steps"][1]
    step["metadata"]["not_before"] = {
        "version": 1,
        "seconds": offset,
        "anchor_step": "ready",
    }
    if not deadline:
        step["metadata"].pop("deadline")
    return WorkflowExperiment.from_dict(data)


def start(run):
    for name in ["a", "b"]:
        run.submit(name, active(run, name)["id"], {"ready": "Ready"})


def test_early_answers_do_not_bypass_release_or_create_delivery(tmp_path, clock):
    run = LiveWorkflow(released(), tmp_path)
    try:
        start(run)
        waiting = run.snapshot("a")
        assert waiting["items"] == []
        assert waiting["next_release_at"] == "2026-12-07T00:00:05+00:00"
        item = run.store.items(run.instance_id, step_name="timed")[0]
        assert run.store.rendered_item(item["id"]) is None
        with pytest.raises(ValueError, match="not ready"):
            run.coordinator.open(item["id"])
        with pytest.raises(ValueError, match="cannot accept"):
            run.coordinator.submit(item["id"], {"number": 1}, idempotency_key="early")
        clock(4.999)
        assert not run.coordinator.advance_time(run.instance_id)
        clock(0.001)
        assert active(run, "a")["step"] == "timed"
        assert active(run, "a")["deadline"]["due_at"] == "2026-12-07T00:00:10+00:00"
    finally:
        run.close()


def test_restart_after_multiple_boundaries_preserves_absolute_release_and_expiry(
    tmp_path, clock
):
    exp = released()
    run = LiveWorkflow(exp, tmp_path)
    start(run)
    run.close()
    clock(20)
    run = LiveWorkflow(exp, tmp_path, resume=True)
    try:
        assert active(run, "a")["step"] == "feedback"
        assert recorded(run, "timed", "a")["response_source"] == "timeout"
        assert (
            run.store.rows("SELECT ready_at FROM workflow_releases")[0]["ready_at"]
            == "2026-12-07T00:00:05+00:00"
        )
    finally:
        run.close()


def test_release_without_expiry_is_supported_and_does_not_reset(tmp_path, clock):
    exp = released(deadline=False)
    run = LiveWorkflow(exp, tmp_path)
    start(run)
    run.close()
    clock(20)
    run = LiveWorkflow(exp, tmp_path, resume=True)
    try:
        assert active(run, "a")["step"] == "timed"
        assert "deadline" not in active(run, "a")
        run.submit("a", active(run, "a")["id"], {"number": 3})
        run.submit("b", active(run, "b")["id"], {"number": 4})
        assert active(run, "a")["step"] == "feedback"
    finally:
        run.close()


@pytest.mark.parametrize(
    "release",
    [
        {},
        {"version": True, "seconds": 1, "anchor_step": "ready"},
        {"version": 1, "seconds": -1, "anchor_step": "ready"},
        {"version": 1, "seconds": True, "anchor_step": "ready"},
        {"version": 1, "seconds": 1, "anchor_step": "missing"},
        {"version": 1, "seconds": 1, "anchor_step": "timed"},
        {"version": 1, "seconds": 1, "anchor_step": "ready", "extra": 1},
        {"version": 1, "seconds": 10, "anchor_step": "ready"},
    ],
)
def test_bad_release_rejected(release):
    data = experiment(anchor=True).to_dict()
    data["workflow"]["steps"][1]["metadata"]["not_before"] = release
    with pytest.raises(ValueError):
        WorkflowExperiment.from_dict(data)


def test_release_only_is_rejected_by_batch_host(tmp_path):
    with pytest.raises(ValueError, match="LiveWorkflow"):
        released(deadline=False).run(tmp_path / "batch")
    assert not (tmp_path / "batch").exists()


def test_equal_creation_times_propagate_skips_in_graph_order(tmp_path, clock):
    from edsl import Agent, QuestionMultipleChoice
    from edsl.workflows import Workflow, WorkflowCoordinator, SQLiteWorkflowStore, role
    from edsl.workflows.definition import AnswerCondition

    w = Workflow("Skip cascade")
    q = QuestionMultipleChoice(
        question_name="choice", question_text="Choose", question_options=["Yes", "No"]
    ).to_survey()
    first = w.step("z_first", q)
    second = w.step(
        "y_second", q, after=first, when=first.answer("choice").equals("Yes")
    )
    third = w.step("x_third", q, after=second)
    w.step("a_final", q, after_settled=third)
    c = WorkflowCoordinator(w.compile(), SQLiteWorkflowStore(tmp_path / "run.sqlite"))
    instance = c.launch([Agent(name="a", traits={})])
    # Deliberately reverse the persisted tie order without changing the graph.
    original = c.store.items
    c.store.items = lambda *args, **kwargs: sorted(
        original(*args, **kwargs), key=lambda row: row["step_name"]
    )
    item = c.store.items(instance, step_name="z_first")[0]
    c.submit(item["id"], {"choice": "No"}, idempotency_key="first")
    states = {row["step_name"]: row["status"] for row in c.store.items(instance)}
    assert states == {
        "z_first": "completed",
        "y_second": "skipped",
        "x_third": "skipped",
        "a_final": "ready",
    }
