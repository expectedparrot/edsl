"""CLI contract tests for serialized shared-state machines and Results."""

import json

from click.testing import CliRunner

from edsl import Results, Survey
from edsl.__main__ import app
from edsl.examples.shared_state.machine_primitives.reason_discovery import build_machine


def test_state_validate_inspect_and_simulate_json_files(tmp_path):
    machine_path = tmp_path / "machine.json"
    machine_path.write_text(build_machine(patience=2).to_json())
    transitions_path = tmp_path / "transitions.json"
    transitions_path.write_text(
        json.dumps(
            [
                {
                    "command": "suggest",
                    "inputs": {"respondent_id": "r1", "reason": "Trust"},
                },
                {
                    "command": "suggest",
                    "inputs": {"respondent_id": "r2", "reason": "Price"},
                },
            ]
        )
    )
    runner = CliRunner()

    validated = runner.invoke(app, ["state", "validate", "--file", str(machine_path)])
    assert validated.exit_code == 0, validated.output
    assert json.loads(validated.output)["data"]["valid"] is True
    assert json.loads(validated.output)["data"]["locally_executable"] is True

    inspected = runner.invoke(app, ["state", "inspect", "--file", str(machine_path)])
    assert inspected.exit_code == 0, inspected.output
    inspected_data = json.loads(inspected.output)["data"]
    assert inspected_data["name"] == "ReasonDiscovery"
    assert inspected_data["commands"] == {
        "select": {
            "inputs": ["reason", "respondent_id"],
            "effects": 9,
            "timing": "after_answer",
            "requires_condition": True,
        },
        "suggest": {
            "inputs": ["reason", "respondent_id"],
            "effects": 8,
            "timing": "after_answer",
            "requires_condition": False,
        },
    }

    simulated = runner.invoke(
        app,
        [
            "state",
            "simulate",
            "--file",
            str(machine_path),
            "--transitions",
            str(transitions_path),
        ],
    )
    assert simulated.exit_code == 0, simulated.output
    simulation = json.loads(simulated.output)["data"]
    assert len(simulation["steps"]) == 2
    assert simulation["final_state"]["reasons"][-2:] == ["Trust", "Price"]


def test_results_state_returns_all_or_one_binding(tmp_path):
    results = Results(survey=Survey([]), data=[])
    results.shared_state = {
        "version": 1,
        "bindings": [
            {"state_id": "poll-a", "exit_snapshots": [{"state": {"votes": 2}}]},
            {"state_id": "poll-b", "exit_snapshots": [{"state": {"votes": 3}}]},
        ],
    }
    results_path = tmp_path / "results.json"
    results_path.write_text(json.dumps(results.to_dict()))
    runner = CliRunner()

    all_bindings = runner.invoke(app, ["results", "state", "--file", str(results_path)])
    assert all_bindings.exit_code == 0, all_bindings.output
    assert json.loads(all_bindings.output)["data"]["binding_count"] == 2

    one_binding = runner.invoke(
        app,
        ["results", "state", "--file", str(results_path), "--binding", "1"],
    )
    assert one_binding.exit_code == 0, one_binding.output
    data = json.loads(one_binding.output)["data"]
    assert data["binding_index"] == 1
    assert data["binding"]["state_id"] == "poll-b"


def test_state_simulate_rejects_bad_transition_json(tmp_path):
    machine_path = tmp_path / "machine.json"
    machine_path.write_text(build_machine(patience=2).to_json())
    transitions_path = tmp_path / "transitions.json"
    transitions_path.write_text('[{"inputs": {}}]')

    result = CliRunner().invoke(
        app,
        [
            "state",
            "simulate",
            "--file",
            str(machine_path),
            "--transitions",
            str(transitions_path),
        ],
    )
    assert result.exit_code == 2
    assert json.loads(result.output)["error"]["code"] == "USAGE_ERROR"


def test_explore_booking_and_replay_cli(tmp_path):
    from edsl.examples.shared_state.machine_primitives.appointment_booking import (
        build_machine,
    )

    machine = tmp_path / "machine.json"
    machine.write_text(build_machine().to_json())
    cases = tmp_path / "calls.json"
    identity = {"reservation_id": "a/b", "respondent_id": "A"}
    cases.write_text(
        json.dumps(
            [
                {"command": "hold", "inputs": {**identity, "slot": "09:00"}},
                {"command": "decide", "inputs": {**identity, "decision": "Confirm"}},
                {"command": "decide", "inputs": {**identity, "decision": "Release"}},
            ]
        )
    )
    runner = CliRunner()
    for command, flag, caption in [
        ("check", "--cases", "Exhaustive for supplied cases"),
        ("simulate", "--transitions", "One replayed trace"),
    ]:
        result = runner.invoke(
            app,
            [
                "state",
                command,
                "--file",
                str(machine),
                flag,
                str(cases),
                "--project",
                "/bookings/a~1b/status",
            ],
        )
        assert result.exit_code == 0, result.output
        data = json.loads(result.output)["data"]
        diagram = data["diagram"]
        assert diagram.startswith("stateDiagram-v2\n")
        assert all(
            label in diagram
            for label in ["(missing)", "held", "confirmed", "released", caption]
        )
        if command == "check":
            assert [finding["kind"] for finding in data["findings"]] == ["stuck"]
            assert len(data["edges"]) == 12

    cases.write_text('[{"command":"typo"}]')
    result = runner.invoke(
        app, ["state", "check", "--file", str(machine), "--cases", str(cases)]
    )
    assert result.exit_code == 5
    assert json.loads(result.output)["error"]["code"] == "VALIDATION_ERROR"


def test_state_plan_measurements(tmp_path):
    from edsl.sharedstate import Simulation

    path = tmp_path / "measured.json"
    args = [
        "state",
        "plan",
        "--example",
        "opinions",
        "--measure",
        "size",
        "count",
        "opinions",
    ]
    runner = CliRunner()
    result = runner.invoke(
        app, args + ["--measure", "avg", "mean", "opinions", "-o", str(path)]
    )
    assert result.exit_code == 0, result.output
    response = json.loads(result.output)
    assert response["status"] == "ok" and not response["warnings"]
    assert response["data"]["measurements"] == ["size", "avg"]
    row = Simulation.from_json(path.read_text()).run().rows["runs"][0]
    assert row["size"] == 4 and row["avg"] == row["mean"]
    for name, source in [("size", "opinions"), ("avg", "private")]:
        bad = runner.invoke(app, args + ["--measure", name, "count", source])
        assert bad.exit_code == 5, bad.output
        assert json.loads(bad.output)["status"] == "error"


def test_state_measure_default_views(tmp_path):
    from dataclasses import replace

    from edsl.examples.shared_state.simulation_plans import opinions
    from edsl.sharedstate import SimulationResults

    saved = replace(opinions(), record={}, history=True).run()
    source = tmp_path / "default.json"
    source.write_text(saved.to_json())
    dest = tmp_path / "measured.json"
    result = CliRunner().invoke(
        app,
        [
            "state",
            "measure",
            str(source),
            "--add",
            "size",
            "count",
            "people.opinion",
            "-o",
            str(dest),
        ],
    )
    assert result.exit_code == 0, result.output
    response = json.loads(result.output)
    assert response["status"] == "ok" and not response["warnings"]
    measured = SimulationResults.from_json(dest.read_text())
    for table in ("runs", "rounds"):
        assert saved.rows[table]
        assert measured.rows[table] == [dict(row, size=4) for row in saved.rows[table]]


def test_state_measure_offline_preserves_logs(tmp_path):
    from edsl.examples.shared_state.simulation_plans import opinions
    from edsl.sharedstate import SimulationResults

    result = opinions().run()
    result.rows["decisions"] = [{"answer": "sensitive reply"}]
    source = tmp_path / "original.json"
    source.write_text(result.to_json())
    dest = tmp_path / "offline.json"
    runner = CliRunner()
    cmd = ["state", "measure", str(source), "-o", str(dest), "--add", "size", "count"]
    bad = runner.invoke(app, cmd + ["absent"])
    assert bad.exit_code == 5 and not dest.exists()
    added = runner.invoke(app, cmd + ["opinions"])
    assert added.exit_code == 0, added.output
    assert "sensitive reply" not in added.output
    assert json.loads(added.output)["data"]["measurements"] == ["size"]
    measured = SimulationResults.from_json(dest.read_text())
    assert all(r["size"] == 4 for r in measured.rows["rounds"] + measured.rows["runs"])
    assert measured.rows["decisions"] == result.rows["decisions"]
    assert source.read_text() == result.to_json()
    assert runner.invoke(app, cmd + ["opinions"]).exit_code == 1
