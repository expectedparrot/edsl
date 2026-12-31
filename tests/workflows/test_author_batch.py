"""Local command batches preserve native validation, ordering and failure receipts."""

import json
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner
from edsl.__main__ import app


def commands(folder):
    draft, machine, survey = [
        str(folder / name) for name in ["draft.json", "ledger.json", "survey.ep"]
    ]
    return [
        ["state", "init", "--name", "Ledger", "--output", machine],
        [
            "state",
            "field",
            machine,
            "--name",
            "total",
            "--type",
            "number",
            "--initial",
            "0",
        ],
        [
            "state",
            "command",
            machine,
            "--name",
            "add",
            "--input",
            "amount=number(minimum=0)",
        ],
        [
            "state",
            "effect",
            machine,
            "--command",
            "add",
            "--set",
            "total",
            'field("total")+arg("amount")',
        ],
        [
            "surveys",
            "create",
            "--question-type",
            "numerical",
            "--question-name",
            "amount",
            "--question-text",
            "Literal $(not_shell); 'quoted' {{ 7*7 }}",
            "--output",
            survey,
        ],
        ["orchestration", "author", "init", "--name", "Batch test", "--output", draft],
        [
            "orchestration",
            "author",
            "participant",
            draft,
            "--name",
            "a",
            "--instruction",
            "Follow the rules.",
        ],
        [
            "orchestration",
            "author",
            "state",
            draft,
            "--name",
            "ledger",
            "--machine",
            f"ledger={machine}",
        ],
        [
            "orchestration",
            "author",
            "step",
            draft,
            "--name",
            "choose",
            "--participant",
            "a",
            "--survey",
            survey,
        ],
        [
            "orchestration",
            "author",
            "state-write",
            draft,
            "--step",
            "choose",
            "--state",
            "ledger",
            "--machine",
            "ledger",
            "--scope",
            "g",
            "--command",
            "add",
            "--input-answer",
            "amount=amount",
        ],
        [
            "orchestration",
            "author",
            "case-answer",
            draft,
            "--case",
            "three",
            "--step",
            "choose",
            "--participant",
            "a",
            "--answer-json",
            "amount=3",
        ],
        [
            "orchestration",
            "author",
            "case-event",
            draft,
            "--case",
            "three",
            "--step",
            "choose",
            "--participant",
            "a",
            "--status",
            "applied",
        ],
        [
            "orchestration",
            "author",
            "case-state",
            draft,
            "--case",
            "three",
            "--state",
            "ledger",
            "--machine",
            "ledger",
            "--scope",
            "g",
            "--field",
            "total=3",
        ],
        [
            "orchestration",
            "author",
            "build",
            draft,
            "--output",
            str(folder / "experiment.json"),
        ],
        ["orchestration", "validate", "--file", str(folder / "experiment.json")],
        [
            "orchestration",
            "explain",
            "--file",
            str(folder / "experiment.json"),
            "--output",
            str(folder / "walkthrough.html"),
        ],
        [
            "orchestration",
            "author",
            "rehearse",
            draft,
            "--output",
            str(folder / "rehearsals"),
        ],
    ]


def run_batch(tmp_path, rows, *extra):
    source = tmp_path / "commands.jsonl"
    source.write_text("\n".join(json.dumps(row) for row in rows) + "\n")
    result = CliRunner().invoke(
        app,
        [
            "orchestration",
            "author",
            "batch",
            "--commands",
            str(source),
            *map(str, extra),
        ],
    )
    return result, json.loads(result.output)


def test_batch_matches_individual_commands_and_rehearsal(tmp_path):
    one, batch = tmp_path / "individual", tmp_path / "batch"
    one.mkdir()
    batch.mkdir()
    runner = CliRunner()
    for argv in commands(one):
        result = runner.invoke(app, argv)
        assert result.exit_code == 0, result.output
    receipts = tmp_path / "receipts"
    result, payload = run_batch(tmp_path, commands(batch), "--receipts", receipts)
    assert result.exit_code == 0, result.output
    assert payload["data"]["completed"] == 17
    assert json.loads((one / "experiment.json").read_text()) == json.loads(
        (batch / "experiment.json").read_text()
    )
    assert (one / "walkthrough.html").read_bytes() == (
        batch / "walkthrough.html"
    ).read_bytes()
    saved = json.loads((receipts / "0017.json").read_text())
    assert saved["data"]["rehearsals"][0]["event_checks"] == 1
    assert saved["data"]["rehearsals"][0]["state_checks"] == 1
    assert (
        json.loads((receipts / "0005.command.json").read_text())[1:]
        == commands(batch)[4]
    )
    assert json.loads((receipts / "0017.exit.json").read_text())["exit_code"] == 0


def test_failure_keeps_earlier_edits_and_does_not_run_later_commands(tmp_path):
    machine, later, receipts = (
        tmp_path / "ledger.json",
        tmp_path / "later.json",
        tmp_path / "receipts",
    )
    rows = [
        ["state", "init", "--name", "Ledger", "--output", str(machine)],
        [
            "state",
            "field",
            str(machine),
            "--name",
            "bad",
            "--type",
            "integer",
            "--initial",
            "true",
        ],
        ["state", "init", "--name", "Later", "--output", str(later)],
    ]
    result, payload = run_batch(tmp_path, rows, "--receipts", receipts)
    assert result.exit_code == 5
    assert payload["error"]["code"] == "BATCH_COMMAND_FAILED"
    assert payload["error"]["details"][0]["completed"] == 1
    assert machine.exists() and json.loads(machine.read_text())["fields"] == {}
    assert not later.exists() and not (receipts / "0003.json").exists()
    assert json.loads((receipts / "0002.json").read_text())["status"] == "error"
    original = machine.read_bytes()
    result, _ = run_batch(tmp_path, rows, "--receipts", receipts)
    assert result.exit_code == 2 and machine.read_bytes() == original


@pytest.mark.parametrize(
    "bad",
    [
        ["run", "jobs.ep"],
        ["orchestration", "serve"],
        ["orchestration", "author", "batch"],
        ["state", "init", 3],
        {"argv": []},
    ],
)
def test_preflight_rejects_entire_list_before_any_mutation(tmp_path, bad):
    target = tmp_path / "not-created.json"
    rows = [["state", "init", "--name", "First", "--output", str(target)], bad]
    result, _ = run_batch(tmp_path, rows, "--receipts", tmp_path / "receipts")
    assert (
        result.exit_code == 2
        and not target.exists()
        and not (tmp_path / "receipts").exists()
    )


def test_check_only_and_native_usage_failure(tmp_path):
    rows = [["state", "init", "--name", "Missing output"]]
    result, payload = run_batch(tmp_path, rows, "--check-only")
    assert result.exit_code == 0 and payload["data"]["executed"] is False
    result, payload = run_batch(tmp_path, rows, "--receipts", tmp_path / "receipts")
    assert result.exit_code == 2 and "--output" in payload["error"]["message"]


def test_warning_and_diagnostic_receipts_and_raw_output_failure(tmp_path, monkeypatch):
    from edsl.cli_shared import output

    def diagnostic(**kwargs):
        print("saved diagnostic", file=sys.stderr)
        output({"value": 1}, warnings=["example warning"])

    command = app.commands["state"].commands["inspect"]
    monkeypatch.setattr(command, "callback", diagnostic)
    rows = [["state", "inspect", "--file", "placeholder.json"]]
    result, payload = run_batch(tmp_path, rows, "--receipts", tmp_path / "warnings")
    assert result.exit_code == 0, result.output
    assert payload["warnings"] == [{"command": 1, "warning": "example warning"}]
    assert (tmp_path / "warnings/0001.stderr").read_text() == "saved diagnostic\n"

    monkeypatch.setattr(command, "callback", lambda **kwargs: print('{"raw":true}'))
    result, payload = run_batch(tmp_path, rows, "--receipts", tmp_path / "raw")
    assert (
        result.exit_code == 5 and "JSON status envelope" in payload["error"]["message"]
    )
    assert json.loads((tmp_path / "raw/0001.json").read_text()) == {"raw": True}


def test_player_binding_is_construction_but_player_execution_is_not(tmp_path):
    from edsl.cli_commands.orchestration_author_batch import read_commands

    path = tmp_path / "commands.jsonl"
    command = [
        "orchestration",
        "players",
        "set",
        "--file",
        "game.json",
        "--machine",
        "strategy.json",
        "--participant",
        "A",
    ]
    path.write_text(json.dumps(command) + "\n")
    assert read_commands(path) == [command]
    for command in [
        ["orchestration", "run", "--players", "bindings.json"],
        ["orchestration", "players", "run"],
    ]:
        path.write_text(json.dumps(command) + "\n")
        with pytest.raises(
            ValueError, match="local state, survey or experiment construction"
        ):
            read_commands(path)
