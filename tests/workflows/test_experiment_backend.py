"""Persisted Python/Rust parity and reuse, including stateful offline players."""

import json
import os
import sqlite3
from dataclasses import replace

import pytest
from click.testing import CliRunner
from test_players import alternating, automatic, records

from edsl import Agent, QuestionNumerical, Survey
from edsl.__main__ import app
from edsl.sharedstate import (
    Command,
    Machine,
    SharedState,
    SharedStateMap,
    StateType,
    arg,
    assign,
    current,
    field,
    record,
    reduce,
    reject,
    state_field,
    when,
)
from edsl.sharedstate.dsl_runtime import Runtime
from edsl.sharedstate.resources import ExecutionLimits
from edsl.sharedstate.rust_compiler import RustCompiler
from edsl.workflows import (
    ExecutionPlan,
    Workflow,
    WorkflowExperiment,
    role,
    state_machine,
)
from edsl.workflows.definition import MachineCompleteCondition

rust = pytest.mark.skipif(
    os.environ.get("EDSL_TEST_RUST") != "1",
    reason="Set EDSL_TEST_RUST=1 to compile real workers",
)


def inventory_game():
    ledger = Machine(
        name="stock",
        constants={},
        fields={
            "stock": state_field(StateType.integer(), 2),
            "closed": state_field(StateType.boolean(), False),
        },
        commands={
            "take": Command(
                inputs={"quantity": StateType.integer()},
                effects=(
                    when(arg("quantity") > field("stock"), reject("empty")),
                    assign("stock", field("stock") - arg("quantity")),
                ),
            )
        },
        view={
            "remaining": field("stock"),
            "viewer": current("role"),
            "label": current("view_parameters.label"),
            "closed": current("closed"),
        },
        complete_when=field("stock") == 0,
        close_effects=(assign("closed", True),),
    )
    player = Machine(
        name="buyer",
        constants={},
        fields={"visits": state_field(StateType.integer(), 0)},
        commands={
            "decide": Command(
                inputs={"observation": StateType.any()},
                effects=(assign("visits", field("visits") + 1),),
            )
        },
        view={"answers": record(quantity=1)},
    )
    state = SharedStateMap(SharedState(stock=ledger), state_id="stock")
    handle = state.by("group").stock
    survey = Survey(
        [QuestionNumerical(question_name="quantity", question_text="Take how many?")]
    )
    flow = Workflow("inventory")
    previous = None
    for name in ["first", "overdraw"]:
        previous = flow.step(
            name,
            survey,
            after=previous,
            reads=(handle.read(view_parameters={"label": name}),),
            writes=(handle.take(quantity=survey.questions[0].answer),),
        )
    flow.step(
        "close",
        survey,
        after=previous,
        when=MachineCompleteCondition(handle.is_complete()),
        writes=(handle.close(),),
        reads=(handle.read(view_parameters={"label": "close"}),),
    )
    agents = [Agent(name=name, traits={"role": name}) for name in ["A", "B"]]
    plan = ExecutionPlan()
    for agent in agents:
        plan = plan.bind(role(agent.name), state_machine(player))
    return WorkflowExperiment(flow.compile(), [state], agents, plan)


def state_trace(root):
    with sqlite3.connect(root / "state-0.sqlite") as db:
        rows = [
            json.loads(r[0])
            for r in db.execute("SELECT payload FROM state_events ORDER BY sequence")
        ]
    keys = [
        "kind",
        "scope",
        "target",
        "version",
        "command",
        "inputs",
        "state",
        "value",
        "status",
        "reason_code",
        "outcomes",
    ]
    return [{k: r[k] for k in keys if k in r} for r in rows]


def decisions(root):
    return [
        {k: r[k] for k in ["step", "participant", "status", "response"]}
        for r in records(root)
    ]


@rust
def test_durable_parity_private_views_rejections_close_and_worker_reuse(tmp_path):
    exp = inventory_game()
    exp.run(tmp_path / "python")
    with exp.runner(backend="rust") as runner:
        worker = runner.runtime.compiler._worker
        assert (
            len(runner.runtime.compiler.names) == 2
        )  # one game, one shared policy definition
        for name in ["rust-1", "rust-2"]:
            assert runner.run(tmp_path / name)["completed_items"] == 6
            assert runner.runtime.compiler._worker is worker
            assert state_trace(tmp_path / name) == state_trace(tmp_path / "python")
            assert decisions(tmp_path / name) == decisions(tmp_path / "python")
            assert (
                WorkflowExperiment.load(tmp_path / name / "experiment.json").to_dict()
                == exp.to_dict()
            )
    assert worker.poll() is not None
    trace = state_trace(tmp_path / "rust-1")
    assert sum(r.get("reason_code") == "empty" for r in trace) == 2
    assert {r["value"]["viewer"] for r in trace if r["kind"] == "read"} == {"A", "B"}
    assert trace[-1]["state"]["stock"] == {"stock": 0, "closed": True}


@rust
def test_resume_after_proposal_reuses_decision_and_rejects_backend_switch(
    tmp_path, monkeypatch
):
    from edsl.workflows.coordinator import WorkflowCoordinator

    exp = inventory_game()
    original = WorkflowCoordinator.submit

    def interrupted(*args, **kwargs):
        raise KeyboardInterrupt()

    monkeypatch.setattr(WorkflowCoordinator, "submit", interrupted)
    with pytest.raises(KeyboardInterrupt):
        exp.run(tmp_path / "run", backend="rust")
    first = records(tmp_path / "run")[0]
    with pytest.raises(ValueError, match="backend"):
        exp.run(tmp_path / "run", resume=True)
    monkeypatch.setattr(WorkflowCoordinator, "submit", original)
    assert (
        exp.run(tmp_path / "run", backend="rust", resume=True)["status"] == "completed"
    )
    rows = records(tmp_path / "run")
    assert len(rows) == 6
    assert rows[0]["request"] == first["request"]
    assert rows[0]["response"] == first["response"]
    assert [
        r["response"]["state"]["visits"] for r in rows if r["participant"] == "A"
    ] == [1, 2, 3]


@rust
def test_cli_repeated_games_and_saved_answer_replay(tmp_path):
    exp = inventory_game()
    path = tmp_path / "experiment.json"
    exp.save(path)
    result = CliRunner().invoke(
        app,
        [
            "orchestration",
            "run",
            "--file",
            str(path),
            "--output",
            str(tmp_path / "games"),
            "--backend",
            "rust",
            "--iterations",
            "3",
        ],
    )
    assert result.exit_code == 0, result.output
    reply = json.loads(result.output)
    assert reply["status"] == "ok" and reply["warnings"] == []
    runs = reply["data"]["simulation"]["runs"]
    assert len(runs) == 3 and all(r["completed_items"] == 6 for r in runs)
    root = tmp_path / "games"
    assert state_trace(root / "run-0001") == state_trace(root / "run-0003")
    responses = json.loads((root / "run-0001/responses.json").read_text())
    exp.run(tmp_path / "replay", backend="rust", responses=responses)
    assert state_trace(tmp_path / "replay") == state_trace(root / "run-0001")
    assert records(tmp_path / "replay") == []


def test_unsupported_player_fails_before_output_or_compilation(tmp_path, monkeypatch):
    policy = replace(
        alternating(), view={"answers": record(action=reduce("tail", [1, 2, 3], count=2))}
    )
    exp = automatic(state_machine(policy), rounds=1)

    def forbidden(*args, **kwargs):
        pytest.fail("Build should not start for an unsupported machine")

    monkeypatch.setattr(RustCompiler, "build", forbidden)
    with pytest.raises(ValueError, match="reducer:tail"):
        exp.run(tmp_path / "run", backend="rust")
    assert not (tmp_path / "run").exists()


def test_missing_cargo_returns_json_without_creating_run(tmp_path, monkeypatch):
    path = tmp_path / "game.json"
    inventory_game().save(path)
    monkeypatch.setenv("PATH", "")
    result = CliRunner().invoke(
        app,
        [
            "orchestration",
            "run",
            "--file",
            str(path),
            "--output",
            str(tmp_path / "run"),
            "--backend",
            "rust",
        ],
    )
    assert result.exit_code != 0
    reply = json.loads(result.output)
    assert reply["status"] == "error" and "Cargo" in reply["error"]["message"]
    assert not (tmp_path / "run").exists()


def test_python_backend_does_not_compile_and_repeated_state_resets(
    tmp_path, monkeypatch
):
    def forbidden(*args, **kwargs):
        pytest.fail("Python path must not instantiate the Rust compiler")

    monkeypatch.setattr(RustCompiler, "__init__", forbidden)
    exp = inventory_game()
    result = exp.run_many(tmp_path / "games", iterations=2)
    assert result["status"] == "completed"
    assert state_trace(tmp_path / "games/run-0001") == state_trace(
        tmp_path / "games/run-0002"
    )
    with pytest.raises(FileExistsError):
        exp.run_many(tmp_path / "games", iterations=2)
    with pytest.raises(ValueError, match="positive integer"):
        exp.run_many(tmp_path / "bad", iterations=0)
    assert not (tmp_path / "bad").exists()


def test_rust_custom_limits_are_not_silently_ignored(tmp_path):
    exp = inventory_game()
    exp.runtime = Runtime(limits=ExecutionLimits(max_steps=100))
    with pytest.raises(ValueError, match="custom interpreter limits"):
        exp.run(tmp_path / "run", backend="rust")
    assert not (tmp_path / "run").exists()


@rust
def test_worker_closes_after_failure_and_collection_records_interruption(
    tmp_path, monkeypatch
):
    exp = inventory_game()
    with exp.runner(backend="rust") as runner:
        worker = runner.runtime.compiler._worker

        def fail(*args, **kwargs):
            raise RuntimeError("deliberate failure")

        monkeypatch.setattr(runner.experiment, "_run_offline", fail)
        with pytest.raises(RuntimeError, match="deliberate failure"):
            runner.run_many(tmp_path / "games", iterations=2)
        receipt = json.loads((tmp_path / "games/simulation.json").read_text())
        assert receipt["status"] == "interrupted" and receipt["runs"] == []
    assert worker.poll() is not None


def test_replay_does_not_compile_unsupported_machine_players(tmp_path, monkeypatch):
    policy = alternating()
    policy = replace(
        policy, view={**policy.view, "unused": reduce("tail", [1, 2, 3], count=2)}
    )
    exp = automatic(state_machine(policy), rounds=1)
    exp.run(tmp_path / "original")
    replies = json.loads((tmp_path / "original/responses.json").read_text())
    monkeypatch.setenv("PATH", "")
    # This game has workflow payoffs, no shared-state machines. On replay there
    # is therefore nothing to compile, and the unsupported policy is bypassed.
    result = exp.run(tmp_path / "replay", backend="rust", responses=replies)
    assert result["status"] == "completed"
    assert records(tmp_path / "replay") == []


def test_runner_freezes_definition_and_rejects_internal_mutation(tmp_path):
    exp = inventory_game()
    with exp.runner() as runner:
        exp.metadata["edited_after_preparation"] = True
        assert runner.run(tmp_path / "frozen")["status"] == "completed"
        frozen = json.loads((tmp_path / "frozen/experiment.json").read_text())
        assert "edited_after_preparation" not in frozen["metadata"]
        runner.experiment.metadata["unexpected_edit"] = True
        with pytest.raises(ValueError, match="changed after preparing"):
            runner.run(tmp_path / "modified")
    with pytest.raises(RuntimeError, match="context manager"):
        runner.run(tmp_path / "closed")
    assert not (tmp_path / "modified").exists()
    assert not (tmp_path / "closed").exists()


def test_failed_resume_does_not_rewrite_backend_provenance(tmp_path):
    exp = inventory_game()
    exp.run(tmp_path / "run")
    path = tmp_path / "run/execution-backend.json"
    before = path.read_text()
    responses = json.loads((tmp_path / "run/responses.json").read_text())
    with pytest.raises(ValueError, match="switch"):
        exp.run(tmp_path / "run", resume=True, responses=responses)
    assert path.read_text() == before
    altered = json.loads(before)
    altered["machine_fingerprints"] = []
    path.write_text(json.dumps(altered))
    with pytest.raises(ValueError, match="metadata changed"):
        exp.run(tmp_path / "run", resume=True)
    assert json.loads(path.read_text()) == altered
