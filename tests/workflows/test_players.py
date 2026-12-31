"""Offline strategies use ordinary observations and durable submissions."""

import json
import sys

import pytest
from click.testing import CliRunner

from edsl.__main__ import app
from edsl.sharedstate import (
    Command,
    Machine,
    StateType,
    arg,
    assign,
    choose,
    field,
    record,
    state_field,
    when,
)
from edsl.workflows import WorkflowExperiment, programmatic, state_machine
from edsl.workflows.players import CommandPlayer, bind_players
from edsl.workflows.templates import load_template


def alternating():
    deciding = (
        arg("observation").get("questions").at(0).get("question_name") == "action"
    )
    return Machine(
        name="alternating",
        constants={},
        fields={
            "next": state_field(StateType.text(), "Opera"),
            "answer": state_field(StateType.map(), {}),
        },
        commands={
            "decide": Command(
                inputs={"observation": StateType.any()},
                effects=(
                    assign(
                        "answer",
                        choose(
                            deciding,
                            record(action=field("next")),
                            record(acknowledge="Continue"),
                        ),
                    ),
                    when(
                        deciding,
                        assign(
                            "next",
                            choose(field("next") == "Opera", "Football", "Opera"),
                        ),
                    ),
                ),
            )
        },
        view={"answers": field("answer")},
    )


def game(rounds=3):
    return load_template("battle-of-sexes").expand(
        {"rounds": rounds, "full_feedback": True}
    )


def automatic(spec, rounds=3):
    exp = game(rounds)
    return bind_players(exp, [a.name for a in exp.agents], spec)


def records(path):
    return [
        json.loads(line)
        for line in (path / "player-decisions.jsonl").read_text().splitlines()
    ]


def test_machine_players_are_portable_private_and_replayable(tmp_path):
    exp = WorkflowExperiment.from_dict(
        automatic(state_machine(alternating())).to_dict()
    )
    result = exp.run(tmp_path / "first")
    assert result["completed_items"] == 12
    rows = records(tmp_path / "first")
    for name in ["group-1-player-1", "group-1-player-2"]:
        decisions = [
            r
            for r in rows
            if r["participant"] == name and "action" in r["response"]["answers"]
        ]
        assert [r["response"]["answers"]["action"] for r in decisions] == [
            "Opera",
            "Football",
            "Opera",
        ]
        assert decisions[0]["request"]["state"]["next"] == "Opera"
        assert set(decisions[0]["request"]["observation"]) == {
            "step",
            "participant",
            "questions",
            "shared_state",
            "participant_history",
        }
        assert "workflow" not in decisions[0]["request"]["observation"]
    replay = json.loads((tmp_path / "first/responses.json").read_text())
    assert exp.run(tmp_path / "replay", responses=replay)["status"] == "completed"
    assert records(tmp_path / "replay") == []
    assert json.loads((tmp_path / "replay/responses.json").read_text()) == replay
    exp.run(tmp_path / "second")
    assert json.loads((tmp_path / "second/responses.json").read_text()) == replay


def test_callable_gets_own_state_and_only_frozen_observations(tmp_path):
    exp = automatic(
        programmatic(
            "network-v1", config={"weights": "checkpoint-42"}, initial_state=0
        ),
        rounds=2,
    )
    seen = []

    def network(request):
        seen.append(request)
        assert request["config"] == {"weights": "checkpoint-42"}
        questions = request["observation"]["questions"]
        answers = {q["question_name"]: q["question_options"][0] for q in questions}
        return {"answers": answers, "state": request["state"] + 1}

    with pytest.raises(ValueError, match="Missing runtime"):
        exp.run(tmp_path / "missing")
    assert not (tmp_path / "missing").exists()
    exp.run(tmp_path / "run", players={"network-v1": network})
    for name in [a.name for a in exp.agents]:
        assert [
            r["state"] for r in seen if r["observation"]["participant"]["name"] == name
        ] == [0, 1, 2, 3]
    replay = json.loads((tmp_path / "run/responses.json").read_text())
    exp.run(tmp_path / "replay", responses=replay)
    assert len(seen) == 8


def test_resume_reuses_prepared_decision_without_recalling_player(
    tmp_path, monkeypatch
):
    from edsl.workflows.coordinator import WorkflowCoordinator

    exp = automatic(programmatic("policy", initial_state=0), rounds=1)
    calls = []

    def policy(request):
        calls.append(request["decision_id"])
        return {
            "answers": {
                q["question_name"]: q["question_options"][0]
                for q in request["observation"]["questions"]
            },
            "state": request["state"] + 1,
        }

    original = WorkflowCoordinator.submit
    failed = False

    def crash(self, *args, **kwargs):
        nonlocal failed
        if not failed:
            failed = True
            raise RuntimeError("simulated interruption after proposal")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(WorkflowCoordinator, "submit", crash)
    with pytest.raises(RuntimeError, match="simulated interruption"):
        exp.run(tmp_path, players={"policy": policy})
    assert len(calls) == 1
    assert records(tmp_path)[0]["status"] != "completed"
    assert (
        exp.run(tmp_path, resume=True, players={"policy": policy})["status"]
        == "completed"
    )
    assert len(calls) == len(set(calls)) == 4
    assert [r["response"]["state"] for r in records(tmp_path)] == [1, 1, 2, 2]


def test_invalid_action_does_not_advance_player_state(tmp_path):
    exp = automatic(programmatic("bad", initial_state=0), rounds=1)

    def bad(request):
        return {"answers": {"action": "Not an option"}, "state": 99}

    with pytest.raises(ValueError, match="question constraints"):
        exp.run(tmp_path, players={"bad": bad})
    assert all(r["status"] != "completed" for r in records(tmp_path))
    assert json.loads((tmp_path / "responses.json").read_text()) == []


def test_cli_attaches_machine_and_programmatic_player_and_replays(tmp_path):
    source = tmp_path / "game.json"
    game(1).save(source)
    machine = tmp_path / "player.json"
    machine.write_text(alternating().to_json())
    script = tmp_path / "network.py"
    script.write_text("""import json, sys
request = json.load(sys.stdin)
print(json.dumps({"answers": {q["question_name"]: q["question_options"][0] for q in request["observation"]["questions"]}, "state": None}))
""")
    bindings = tmp_path / "bindings.json"
    bindings.write_text(
        json.dumps(
            {
                "version": 1,
                "adapters": {"network": {"argv": [sys.executable, str(script)]}},
            }
        )
    )
    runner = CliRunner()

    def invoke(args):
        result = runner.invoke(app, ["orchestration", *args])
        assert result.exit_code == 0, result.output
        envelope = json.loads(result.output)
        assert envelope["status"] == "ok"
        return envelope["data"]

    invoke(
        [
            "players",
            "set",
            "--file",
            str(source),
            "--participant",
            "group-1-player-1",
            "--machine",
            str(machine),
            "--output",
            str(tmp_path / "one.json"),
        ]
    )
    invoke(
        [
            "players",
            "set",
            "--file",
            str(tmp_path / "one.json"),
            "--participant",
            "group-1-player-2",
            "--adapter",
            "network",
            "--output",
            str(tmp_path / "both.json"),
        ]
    )
    result = invoke(
        [
            "run",
            "--file",
            str(tmp_path / "both.json"),
            "--players",
            str(bindings),
            "--output",
            str(tmp_path / "run"),
        ]
    )
    assert result["run"]["completed_items"] == 4
    assert len(records(tmp_path / "run")) == 4
    script.unlink()
    bindings.unlink()
    result = invoke(
        [
            "run",
            "--file",
            str(tmp_path / "both.json"),
            "--responses",
            str(tmp_path / "run/responses.json"),
            "--output",
            str(tmp_path / "replay"),
        ]
    )
    assert result["run"]["status"] == "completed"


@pytest.mark.parametrize(
    "response",
    [{}, {"answers": [], "state": None}, {"answers": {}, "state": float("nan")}],
)
def test_malformed_player_response_is_rejected(tmp_path, response):
    exp = automatic(programmatic("bad"), rounds=1)
    with pytest.raises((ValueError, TypeError)):
        exp.run(tmp_path, players={"bad": lambda request: response})
    assert records(tmp_path) == []


def test_command_protocol_errors():
    request = {"test": True}
    with pytest.raises(ValueError, match="JSON"):
        CommandPlayer([sys.executable, "-c", "print('not json')"])(request)
    with pytest.raises(RuntimeError, match="code 2"):
        CommandPlayer([sys.executable, "-c", "raise SystemExit(2)"])(request)
    import subprocess

    with pytest.raises(subprocess.TimeoutExpired):
        CommandPlayer(
            [sys.executable, "-c", "import time; time.sleep(2)"], timeout=0.05
        )(request)


def test_abrupt_interrupt_is_recoverable_under_run_lock(tmp_path, monkeypatch):
    from edsl.workflows.coordinator import WorkflowCoordinator

    exp = automatic(programmatic("policy", initial_state=0), rounds=1)
    calls = []

    def policy(request):
        calls.append(request["decision_id"])
        return {
            "answers": {
                q["question_name"]: q["question_options"][0]
                for q in request["observation"]["questions"]
            },
            "state": request["state"] + 1,
        }

    original = WorkflowCoordinator.submit

    def interrupted(*args, **kwargs):
        raise KeyboardInterrupt()

    monkeypatch.setattr(WorkflowCoordinator, "submit", interrupted)
    with pytest.raises(KeyboardInterrupt):
        exp.run(tmp_path, players={"policy": policy})
    monkeypatch.setattr(WorkflowCoordinator, "submit", original)
    assert (
        exp.run(tmp_path, resume=True, players={"policy": policy})["status"]
        == "completed"
    )
    assert len(calls) == len(set(calls)) == 4


def test_resume_finishes_accepted_submission_before_advancing_player(
    tmp_path, monkeypatch
):
    from edsl.workflows.coordinator import WorkflowCoordinator

    exp = automatic(state_machine(alternating()), rounds=2)
    original = WorkflowCoordinator._commit_submission

    def interrupted(*args):
        raise RuntimeError("accepted but not committed")

    monkeypatch.setattr(WorkflowCoordinator, "_commit_submission", interrupted)
    with pytest.raises(RuntimeError, match="accepted but not committed"):
        exp.run(tmp_path)
    assert records(tmp_path)[0]["status"] == "committing"
    monkeypatch.setattr(WorkflowCoordinator, "_commit_submission", original)
    assert exp.run(tmp_path, resume=True)["status"] == "completed"
    for participant in [a.name for a in exp.agents]:
        choices = [
            r["response"]["answers"]["action"]
            for r in records(tmp_path)
            if r["participant"] == participant and "action" in r["response"]["answers"]
        ]
        assert choices == ["Opera", "Football"]


def test_programmatic_observation_does_not_include_peer_traits(tmp_path):
    data = game(1).to_dict()
    for index, agent in enumerate(data["agents"]):
        agent["traits"]["private_value"] = f"private-seat-{index}"
    exp = WorkflowExperiment.from_dict(data)
    exp = bind_players(exp, [a.name for a in exp.agents], programmatic("observer"))

    def observer(request):
        own = request["observation"]["participant"]["traits"]["private_value"]
        peer = "private-seat-1" if own == "private-seat-0" else "private-seat-0"
        assert peer not in json.dumps(request)
        request["observation"]["participant"]["traits"]["private_value"] = "mutated"
        return {
            "answers": {
                q["question_name"]: q["question_options"][0]
                for q in request["observation"]["questions"]
            }
        }

    exp.run(tmp_path, players={"observer": observer})
    assert all("mutated" not in json.dumps(r["request"]) for r in records(tmp_path))


def test_invalid_machine_and_embedded_external_code_fail_validation():
    from dataclasses import replace

    from edsl.workflows.execution import ExecutorSpec

    with pytest.raises(ValueError, match="observation"):
        automatic(
            state_machine(
                replace(
                    alternating(), commands={"decide": Command(inputs={}, effects=())}
                )
            )
        )
    with pytest.raises(ValueError, match="answers"):
        automatic(state_machine(replace(alternating(), view={})))
    with pytest.raises(ValueError, match="run time"):
        automatic(
            ExecutorSpec("programmatic", {"adapter": "x", "argv": ["do-not-execute"]})
        )


def test_live_host_rejects_offline_players_before_creating_run(tmp_path):
    from edsl.workflows.live import LiveWorkflow

    with pytest.raises(ValueError, match="offline"):
        LiveWorkflow(automatic(state_machine(alternating())), tmp_path / "live")
    assert not (tmp_path / "live").exists()


def test_run_lock_prevents_duplicate_player_invocation(tmp_path):
    from filelock import FileLock, Timeout

    exp = automatic(programmatic("never"), rounds=1)

    def never(request):
        pytest.fail("Concurrent runner invoked a player")

    with FileLock(str(tmp_path.resolve()) + ".lock"), pytest.raises(Timeout):
        exp.run(tmp_path, players={"never": never})


def test_cannot_switch_resume_between_replay_and_player_execution(tmp_path):
    exp = automatic(state_machine(alternating()), rounds=1)
    exp.run(tmp_path)
    with pytest.raises(ValueError, match="switch"):
        exp.run(
            tmp_path,
            resume=True,
            responses=json.loads((tmp_path / "responses.json").read_text()),
        )


def test_player_does_not_silently_ignore_intra_survey_routing():
    from edsl import Agent, QuestionMultipleChoice, Survey
    from edsl.workflows import ExecutionPlan, Workflow, role

    survey = Survey(
        [
            QuestionMultipleChoice(
                question_name="choice",
                question_text="Choose",
                question_options=["A", "B"],
            )
        ]
    )
    survey.add_stop_rule("choice", "choice == 'A'")
    workflow = Workflow("routing")
    workflow.step("choose", survey, assigned_to=role("player"))
    with pytest.raises(ValueError, match="flat-form"):
        WorkflowExperiment(
            workflow.compile(),
            [],
            [Agent(name="Alice", traits={"role": "player"})],
            ExecutionPlan().bind(role("player"), programmatic("network")),
        )
