"""Actual clocks, partial work, durable scores, private competition and AI prompts."""

import json

import pytest

from test_deadlines import clock
from edsl.workflows.live import LiveWorkflow
from edsl.workflows.store import SQLiteWorkflowStore
from edsl.workflows.templates import load_template, route_ai_players


def task(run, i, group=1):
    return run.snapshot(f"group-{group}-worker-{i}")["items"][0]


def submit(run, i, answers, group=1):
    item = task(run, i, group)
    run.submit(f"group-{group}-worker-{i}", item["id"], answers)
    return item


def ledger(run, name, group=1, round=1):
    return (
        run.backends[f"{name}-g{group}-r{round}"]
        .snapshot(f"group-{group}/round-{round}")
        .state["ledger"]
    )


def ready(run, group=1):
    for i in range(1, 5):
        submit(run, i, {"ready": "Ready"}, group)


@pytest.mark.parametrize("name", ["real-effort-piece-rate", "real-effort-tournament"])
def test_partial_effort_expiry_private_views_and_group_independence(
    tmp_path, clock, name
):
    run = LiveWorkflow(
        load_template(name).expand(
            {"task_count": 2, "duration_seconds": 10, "groups": 2}
        ),
        tmp_path / "run",
    )
    try:
        ready(run)
        first = task(run, 1)
        numbers = ledger(run, name)["book"]["1"]
        submit(run, 1, {"answer": sum(numbers["1"])})
        # Each worker can progress independently, while another is still on task 1.
        assert task(run, 1)["step"].endswith("task-2")
        assert task(run, 2)["step"].endswith("task-1")
        assert task(run, 1)["deadline"] == first["deadline"]
        frozen = run.store.rendered_item(task(run, 1)["id"])["shared_state"]["ledger"]
        assert frozen["your_scores"] == {"1": 1}
        assert frozen["your_payoffs"] == {}
        assert "book" not in frozen and "scores" not in frozen and "seed" not in frozen
        clock(9)
        submit(run, 1, {"answer": sum(numbers["2"])})
        clock(1)
        assert task(run, 1)["step"] == "g1-r1-feedback"
        result = ledger(run, name)
        assert result["scores"]["1"] == {
            "Worker 1": 2,
            "Worker 2": 0,
            "Worker 3": 0,
            "Worker 4": 0,
        }
        assert result["attempted"]["1"] == result["scores"]["1"]
        assert result["payoffs"]["1"]["Worker 1"] == (
            2 if name.endswith("piece-rate") else 8
        )
        assert len(run.store.rows("SELECT * FROM workflow_deadline_actions")) == 6
        record = SQLiteWorkflowStore.read_recorded_item(
            run.root / "workflow.sqlite",
            "experiment",
            "g1-r1-block-1-worker-2-task-1",
            "group-1-worker-2",
        )
        assert record["response_source"] == "timeout"
        assert record["answers"] == {"answer": -1}
        assert task(run, 1, group=2)["step"] == "g2-r1-block-1-ready"
        ready(run, group=2)
        assert task(run, 1, group=2)["deadline"]["due_at"] > first["deadline"]["due_at"]
    finally:
        run.close()


def test_timeout_score_write_recovers_once_and_preserves_common_deadline(
    tmp_path, clock, monkeypatch
):
    name = "real-effort-piece-rate"
    experiment = load_template(name).expand({"task_count": 2, "duration_seconds": 10})
    run = LiveWorkflow(experiment, tmp_path / "run")
    ready(run)
    numbers = ledger(run, name)["book"]["1"]
    submit(run, 1, {"answer": sum(numbers["1"])})
    due = task(run, 1)["deadline"]
    backend = run.backends[name + "-g1-r1"]
    original = backend.apply

    def lost_ack(operation):
        original(operation)
        raise RuntimeError("lost score acknowledgement")

    monkeypatch.setattr(backend, "apply", lost_ack)
    clock(10)
    with pytest.raises(RuntimeError, match="lost score"):
        run.coordinator.advance_time(run.instance_id)
    run.close()
    restored = LiveWorkflow(experiment, tmp_path / "run", resume=True)
    try:
        state = ledger(restored, name)
        assert state["scores"]["1"]["Worker 1"] == 1
        assert state["payoffs"]["1"]["Worker 1"] == 1
        assert all(v == 2 for v in state["submitted"]["1"].values())
        assert state["closed"] == {"1": True}
        assert len(restored.store.rows("SELECT * FROM workflow_deadline_actions")) == 7
        assert all(
            restored.store.deadline(row["id"])["due_at"] == due["due_at"]
            for row in restored.store.items("experiment")
            if "-task-" in row["step_name"]
        )
    finally:
        restored.close()


def test_choice_keeps_prior_rank_private_and_competes_against_fixed_baselines(
    tmp_path, clock
):
    name = "compensation-choice"
    run = LiveWorkflow(
        load_template(name).expand({"task_count": 1, "duration_seconds": 10}),
        tmp_path / "run",
    )
    try:
        for block in ["1", "2"]:
            ready(run)
            clock(10)  # no work: every baseline score is zero
            for i in range(1, 5):
                feedback = task(run, i)
                assert (
                    "Your correct count: 0."
                    in feedback["questions"][0]["question_text"]
                )
                assert "payoffs" not in feedback["questions"][0]["question_text"]
                assert (
                    run.store.rendered_item(feedback["id"])["shared_state"]["ledger"][
                        "your_payoffs"
                    ]
                    == {}
                )
                submit(run, i, {"acknowledge": "Continue"})
        for i in range(1, 5):
            submit(run, i, {"scheme": "Tournament"})
        ready(run)
        expected = sum(ledger(run, name)["book"]["3"]["1"])
        for i in range(1, 5):
            submit(run, i, {"answer": expected})
        # All four win their own comparison against three fixed zero baselines.
        # Treating them as current opponents would incorrectly pay only one.
        state = ledger(run, name)
        assert state["payoffs"]["3"] == {f"Worker {i}": 4 for i in range(1, 5)}
        for i in range(1, 5):
            text = task(run, i)["questions"][0]["question_text"]
            assert "'3': 4" in text
            assert "Worker" not in text
    finally:
        run.close()


def test_actual_ai_interview_has_problem_without_answer_key_or_other_scores(tmp_path):
    experiment = route_ai_players(
        load_template("real-effort-piece-rate").expand({"task_count": 1}),
        count=1,
        model="test",
        service="test",
        parameters={"canned_response": "0"},
    )
    run = LiveWorkflow(experiment, tmp_path / "run")
    try:
        ready(run)
        assert run.advance_automatic()
        state = ledger(run, "real-effort-piece-rate")
        assert state["attempted"]["1"]["Worker 4"] == 1
        assert state["scores"]["1"]["Worker 4"] == 0
        result = json.loads(next((run.root / "results").glob("*.json")).read_text())
        prompt = json.dumps(result["data"][0]["prompt"])
        assert "Add these five numbers:" in prompt
        assert "effort-demo" not in prompt and "Worker 1" not in prompt
        assert "payoffs" not in prompt and "book" not in prompt
    finally:
        run.close()
