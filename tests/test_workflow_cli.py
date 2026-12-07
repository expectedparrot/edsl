import csv
import hashlib
import json
import shlex
import subprocess
from pathlib import Path

from click.testing import CliRunner

import edsl.__main__ as cli_module


def invoke(runner: CliRunner, args: list[str]) -> tuple[int, dict]:
    result = runner.invoke(cli_module.app, args)
    return result.exit_code, json.loads(result.output)


def gate_spec(*gates):
    return json.dumps({"gates": list(gates)})


def test_atomic_gate_setup_and_ordered_evidence(tmp_path: Path) -> None:
    runner = CliRunner()
    code, initialized = invoke(
        runner, ["workflow", "init", "--name", "color-survey", "--root", str(tmp_path)]
    )
    assert code == 0
    assert initialized["status"] == "ok"

    spec = gate_spec(
        {
            "name": "plan-approved",
            "description": "User approved",
            "verification": {"type": "user-approval"},
        },
        {
            "name": "report-rendered",
            "description": "HTML exists",
            "verification": {"type": "file-exists", "path": "writeup/report.html"},
        },
    )
    code, configured = invoke(
        runner, ["workflow", "gate", "set", "--root", str(tmp_path), "--json", spec]
    )
    assert code == 0
    assert [gate["name"] for gate in configured["data"]["gates"]] == [
        "plan-approved",
        "report-rendered",
    ]

    code, premature = invoke(
        runner,
        ["workflow", "gate", "verify", "report-rendered", "--root", str(tmp_path)],
    )
    assert code == 1
    assert premature["error"]["code"] == "WORKFLOW_GATE_OUT_OF_SEQUENCE"

    code, passed = invoke(
        runner,
        [
            "workflow",
            "gate",
            "attest",
            "plan-approved",
            "--evidence",
            "Approved in turn 8",
            "--by",
            "user",
            "--root",
            str(tmp_path),
        ],
    )
    assert code == 0
    assert passed["data"]["current_gate"] == "report-rendered"

    code, missing = invoke(
        runner,
        ["workflow", "gate", "verify", "report-rendered", "--root", str(tmp_path)],
    )
    assert code == 1
    assert missing["error"]["code"] == "WORKFLOW_VERIFICATION_FAILED"

    report = tmp_path / "writeup" / "report.html"
    report.parent.mkdir()
    report.write_text("<h1>Color survey</h1>")
    code, complete = invoke(
        runner,
        ["workflow", "gate", "verify", "report-rendered", "--root", str(tmp_path)],
    )
    assert code == 0
    assert complete["data"]["all_gates_passed"] is True
    assert complete["data"]["gates"][1]["evidence"]["sha256"]


def test_gate_set_is_atomic_and_freeze_prevents_replacement(tmp_path: Path) -> None:
    runner = CliRunner()
    invoke(runner, ["workflow", "init", "--name", "study", "--root", str(tmp_path)])
    valid = gate_spec({"name": "first", "verification": {"type": "agent-attestation"}})
    assert (
        invoke(
            runner,
            ["workflow", "gate", "set", "--root", str(tmp_path), "--json", valid],
        )[0]
        == 0
    )

    duplicate = gate_spec(
        {"name": "first", "verification": {"type": "agent-attestation"}},
        {"name": "first", "verification": {"type": "agent-attestation"}},
    )
    code, invalid = invoke(
        runner,
        ["workflow", "gate", "set", "--root", str(tmp_path), "--json", duplicate],
    )
    assert code == 2
    assert invalid["error"]["code"] == "WORKFLOW_SPEC_INVALID"
    status = invoke(runner, ["workflow", "status", "--root", str(tmp_path)])[1]
    assert [gate["name"] for gate in status["data"]["gates"]] == ["first"]

    assert (
        invoke(
            runner,
            [
                "workflow",
                "freeze",
                "--root",
                str(tmp_path),
                "--evidence",
                "User approved gates",
            ],
        )[0]
        == 0
    )
    code, frozen = invoke(
        runner, ["workflow", "gate", "set", "--root", str(tmp_path), "--json", valid]
    )
    assert code == 1
    assert frozen["error"]["code"] == "WORKFLOW_FROZEN"


def test_freeze_preflight_rejects_wrong_make_directory_from_workflow_root(
    tmp_path: Path,
) -> None:
    runner = CliRunner()
    invoke(runner, ["workflow", "init", "--name", "study", "--root", str(tmp_path)])
    spec = gate_spec({
        "name": "checked",
        "verification": {
            "type": "command",
            "command": "make -C sessions/topic_color/study_a qa",
        },
    })
    invoke(runner, [
        "workflow", "gate", "set", "--root", str(tmp_path), "--json", spec,
    ])

    code, failed = invoke(runner, [
        "workflow", "freeze", "--root", str(tmp_path),
        "--evidence", "Approved gates",
    ])

    assert code == 1
    assert failed["error"]["code"] == "WORKFLOW_PREFLIGHT_FAILED"
    assert failed["error"]["details"][0]["cwd"] == str(tmp_path)
    status = invoke(runner, ["workflow", "status", "--root", str(tmp_path)])[1]
    assert status["data"]["frozen"] is False


def test_setup_preflights_before_creating_workflow(tmp_path: Path) -> None:
    runner = CliRunner()
    spec = gate_spec({
        "name": "checked",
        "verification": {"type": "command", "command": "if then"},
    })

    code, failed = invoke(runner, [
        "workflow", "setup", "--name", "study", "--root", str(tmp_path),
        "--json", spec, "--evidence", "Approved gates",
    ])

    assert code == 1
    assert failed["error"]["code"] == "WORKFLOW_PREFLIGHT_FAILED"
    assert not (tmp_path / ".ep-workflow").exists()


def test_gate_set_rejects_non_object_json_with_structured_error(tmp_path: Path) -> None:
    runner = CliRunner()
    invoke(runner, ["workflow", "init", "--name", "study", "--root", str(tmp_path)])

    code, invalid = invoke(
        runner,
        ["workflow", "gate", "set", "--root", str(tmp_path), "--json", "[]"],
    )

    assert code == 2
    assert invalid["error"]["code"] == "WORKFLOW_SPEC_INVALID"


def test_setup_initializes_sets_and_freezes_in_one_call(tmp_path: Path) -> None:
    runner = CliRunner()
    spec = gate_spec(
        {"name": "approved", "verification": {"type": "user-approval"}},
        {"name": "report", "verification": {"type": "file-exists", "path": "report.html"}},
    )

    code, configured = invoke(
        runner,
        [
            "workflow", "setup", "--name", "study", "--root", str(tmp_path),
            "--json", spec, "--evidence", "Approved gate design",
        ],
    )

    assert code == 0
    assert configured["data"] == {
        "root": str(tmp_path), "name": "study", "frozen": True,
        "gate_count": 2, "current_gate": "approved",
    }


def test_setup_rejects_invalid_spec_before_creating_workflow(tmp_path: Path) -> None:
    runner = CliRunner()

    code, invalid = invoke(runner, [
        "workflow", "setup", "--name", "study", "--root", str(tmp_path),
        "--json", "[]", "--evidence", "Approved gate design",
    ])

    assert code == 2
    assert invalid["error"]["code"] == "WORKFLOW_SPEC_INVALID"
    assert not (tmp_path / ".ep-workflow").exists()


def test_verify_advances_all_remaining_objective_gates(tmp_path: Path) -> None:
    runner = CliRunner()
    first = tmp_path / "first.txt"
    second = tmp_path / "second.txt"
    first.write_text("one")
    second.write_text("two")
    spec = gate_spec(
        {"name": "first", "verification": {"type": "file-exists", "path": "first.txt"}},
        {"name": "second", "verification": {"type": "file-exists", "path": "second.txt"}},
    )
    invoke(runner, [
        "workflow", "setup", "--name", "study", "--root", str(tmp_path),
        "--json", spec, "--evidence", "Approved gate design",
    ])

    code, complete = invoke(runner, ["workflow", "verify", "--root", str(tmp_path)])

    assert code == 0
    assert [item["name"] for item in complete["data"]["verified"]] == ["first", "second"]
    assert complete["data"]["all_gates_passed"] is True
    assert complete["data"]["current_gate"] is None


def test_verify_stops_before_later_attestation_gate(tmp_path: Path) -> None:
    runner = CliRunner()
    (tmp_path / "artifact.txt").write_text("done")
    spec = gate_spec(
        {"name": "artifact", "verification": {"type": "file-exists", "path": "artifact.txt"}},
        {"name": "approval", "verification": {"type": "user-approval"}},
    )
    invoke(runner, [
        "workflow", "setup", "--name", "study", "--root", str(tmp_path),
        "--json", spec, "--evidence", "Approved gate design",
    ])

    code, partial = invoke(runner, ["workflow", "verify", "--root", str(tmp_path)])

    assert code == 0
    assert partial["data"]["verified"] == [
        {"name": "artifact", "verification_type": "file-exists"}
    ]
    assert partial["data"]["current_gate"] == "approval"
    assert partial["data"]["stopped"] == "attestation-required"


def test_command_gate_records_output_and_clear_reopens_gate(tmp_path: Path) -> None:
    runner = CliRunner()
    invoke(runner, ["workflow", "init", "--name", "commands", "--root", str(tmp_path)])
    spec = gate_spec(
        {
            "name": "checked",
            "verification": {"type": "command", "command": "printf verified"},
        }
    )
    invoke(runner, ["workflow", "gate", "set", "--root", str(tmp_path), "--json", spec])
    code, verified = invoke(
        runner, ["workflow", "gate", "verify", "checked", "--root", str(tmp_path)]
    )
    assert code == 0
    assert verified["data"]["gates"][0]["evidence"]["stdout"] == "verified"

    code, repeated = invoke(
        runner, ["workflow", "gate", "verify", "checked", "--root", str(tmp_path)]
    )
    assert code == 0
    assert repeated["data"]["already_passed"] is True

    code, cleared = invoke(
        runner,
        [
            "workflow",
            "gate",
            "clear",
            "checked",
            "--reason",
            "Artifact changed",
            "--root",
            str(tmp_path),
        ],
    )
    assert code == 0
    assert cleared["data"]["current_gate"] == "checked"
    assert cleared["data"]["all_gates_passed"] is False


def test_clearing_earlier_gate_invalidates_downstream_passes(tmp_path: Path) -> None:
    runner = CliRunner()
    invoke(runner, ["workflow", "init", "--name", "ordered", "--root", str(tmp_path)])
    spec = gate_spec(
        {"name": "first", "verification": {"type": "agent-attestation"}},
        {"name": "second", "verification": {"type": "agent-attestation"}},
    )
    invoke(runner, ["workflow", "gate", "set", "--root", str(tmp_path), "--json", spec])
    invoke(
        runner,
        [
            "workflow",
            "gate",
            "attest",
            "first",
            "--evidence",
            "done",
            "--root",
            str(tmp_path),
        ],
    )
    invoke(
        runner,
        [
            "workflow",
            "gate",
            "attest",
            "second",
            "--evidence",
            "done",
            "--root",
            str(tmp_path),
        ],
    )

    code, cleared = invoke(
        runner,
        [
            "workflow",
            "gate",
            "clear",
            "first",
            "--reason",
            "Inputs changed",
            "--root",
            str(tmp_path),
        ],
    )
    assert code == 0
    assert cleared["data"]["passed_gates"] == []
    assert cleared["data"]["current_gate"] == "first"


def test_user_approval_requires_user_actor(tmp_path: Path) -> None:
    runner = CliRunner()
    invoke(runner, ["workflow", "init", "--name", "approval", "--root", str(tmp_path)])
    spec = gate_spec({"name": "approved", "verification": {"type": "user-approval"}})
    invoke(runner, ["workflow", "gate", "set", "--root", str(tmp_path), "--json", spec])

    code, rejected = invoke(
        runner,
        [
            "workflow",
            "gate",
            "attest",
            "approved",
            "--evidence",
            "I think so",
            "--root",
            str(tmp_path),
        ],
    )
    assert code == 1
    assert rejected["error"]["code"] == "WORKFLOW_USER_APPROVAL_REQUIRED"


def test_status_discovers_workflow_from_nested_directory(
    tmp_path: Path, monkeypatch
) -> None:
    runner = CliRunner()
    invoke(runner, ["workflow", "init", "--name", "nested", "--root", str(tmp_path)])
    nested = tmp_path / "one" / "two"
    nested.mkdir(parents=True)

    monkeypatch.chdir(nested)
    code, status = invoke(runner, ["workflow", "status"])

    assert code == 0
    assert status["data"]["root"] == str(tmp_path)


def test_command_timeout_uses_structured_error(tmp_path: Path, monkeypatch) -> None:
    runner = CliRunner()
    invoke(runner, ["workflow", "init", "--name", "timeout", "--root", str(tmp_path)])
    spec = gate_spec(
        {
            "name": "checked",
            "verification": {"type": "command", "command": "slow-check"},
        }
    )
    invoke(runner, ["workflow", "gate", "set", "--root", str(tmp_path), "--json", spec])

    def time_out(*args, **kwargs):
        raise subprocess.TimeoutExpired("slow-check", 120)

    monkeypatch.setattr(
        "edsl.cli_commands.workflow_gates.state.subprocess.run", time_out
    )
    code, failed = invoke(
        runner, ["workflow", "gate", "verify", "checked", "--root", str(tmp_path)]
    )

    assert code == 1
    assert failed["error"]["code"] == "WORKFLOW_VERIFICATION_FAILED"
    assert "timed out" in failed["error"]["message"]


def test_gate_verify_defaults_to_current_gate(tmp_path: Path) -> None:
    runner = CliRunner()
    artifact = tmp_path / "report.html"
    artifact.write_text("finished", encoding="utf-8")
    spec = gate_spec({
        "name": "report", "verification": {"type": "artifact", "path": "report.html", "min_bytes": 4},
    })
    invoke(runner, [
        "workflow", "setup", "--name", "study", "--root", str(tmp_path),
        "--json", spec, "--evidence", "Approved",
    ])

    code, complete = invoke(runner, ["workflow", "gate", "verify", "--root", str(tmp_path)])

    assert code == 0
    assert complete["data"]["all_gates_passed"] is True
    assert complete["data"]["gates"][0]["evidence"]["size"] == 8


def test_command_failure_includes_bounded_diagnostics(tmp_path: Path) -> None:
    runner = CliRunner()
    spec = gate_spec({
        "name": "broken",
        "verification": {"type": "command", "command": "printf problem >&2; exit 7"},
    })
    invoke(runner, [
        "workflow", "setup", "--name", "study", "--root", str(tmp_path),
        "--json", spec, "--evidence", "Approved",
    ])

    code, failed = invoke(runner, ["workflow", "verify", "--root", str(tmp_path)])

    assert code == 1
    detail = failed["error"]["details"][0]
    assert detail["gate"] == "broken"
    assert detail["exit_code"] == 7
    assert detail["cwd"] == str(tmp_path)
    assert detail["stderr"] == "problem"


def test_repair_changes_only_unpassed_verifiers_and_preserves_audit(tmp_path: Path) -> None:
    runner = CliRunner()
    original = gate_spec(
        {"name": "approved", "description": "User approved", "verification": {"type": "user-approval"}},
        {"name": "report", "description": "Report is valid", "verification": {"type": "command", "command": "false"}},
    )
    invoke(runner, [
        "workflow", "setup", "--name", "study", "--root", str(tmp_path),
        "--json", original, "--evidence", "Approved",
    ])
    invoke(runner, [
        "workflow", "gate", "attest", "approved", "--root", str(tmp_path),
        "--by", "user", "--evidence", "Approved",
    ])
    (tmp_path / "report.html").write_text("finished", encoding="utf-8")
    repaired = gate_spec(
        {"name": "approved", "description": "User approved", "verification": {"type": "user-approval"}},
        {"name": "report", "description": "Report is valid", "verification": {"type": "artifact", "path": "report.html"}},
    )

    code, result = invoke(runner, [
        "workflow", "repair", "--root", str(tmp_path), "--json", repaired,
        "--reason", "Frozen command referenced a missing checkout path",
    ])

    assert code == 0
    assert result["data"]["repaired"] == ["report"]
    assert invoke(runner, ["workflow", "verify", "--root", str(tmp_path)])[1]["data"]["all_gates_passed"] is True
    events = list((tmp_path / ".ep-workflow" / "events").glob("*_workflow-repaired.json"))
    assert len(events) == 1


def test_repair_rejects_gate_semantic_changes(tmp_path: Path) -> None:
    runner = CliRunner()
    original = gate_spec({"name": "report", "description": "Report is valid", "verification": {"type": "command", "command": "false"}})
    invoke(runner, [
        "workflow", "setup", "--name", "study", "--root", str(tmp_path),
        "--json", original, "--evidence", "Approved",
    ])
    renamed = gate_spec({"name": "shortcut", "description": "Less work", "verification": {"type": "file-exists", "path": "x"}})

    code, result = invoke(runner, [
        "workflow", "repair", "--root", str(tmp_path), "--json", renamed, "--reason", "Shortcut",
    ])

    assert code == 1
    assert result["error"]["code"] == "WORKFLOW_REPAIR_INVALID"


def test_audit_active_file_receipts_in_relocated_folder(tmp_path):
    runner = CliRunner()
    root = tmp_path / "original"
    root.mkdir()
    card = root / "participant card.md"
    card.write_bytes(b"Gate A")
    (root / "sampling.csv").write_bytes(b"east,2")
    gates = gate_spec(
        {"name": "card", "verification": {"type": "file-exists", "path": card.name}},
        {"name": "sheet", "verification": {"type": "artifact", "path": "sampling.csv"}},
        {"name": "printed", "verification": {"type": "command", "command": "echo checked >> print.log"}},
    )
    def workflow(*args):
        return invoke(runner, ["workflow", *args, "--root", str(root)])

    assert workflow("setup", "--name", "release", "--json", gates, "--evidence", "Approved")[0] == 0
    code, empty = workflow("audit-files")
    assert code == cli_module.EXIT_VALIDATION
    assert empty["error"]["code"] == "WORKFLOW_NO_FILE_RECEIPTS"
    assert workflow("verify")[0] == 0
    assert workflow("gate", "clear", "card", "--reason", "Revising the meeting point")[0] == 0
    assert workflow("audit-files")[1]["error"]["code"] == "WORKFLOW_NO_FILE_RECEIPTS"
    card.write_bytes(b"Gate B")
    assert workflow("verify")[0] == 0
    root = root.rename(tmp_path / "moved")
    card = root / card.name
    log = root / "print.log"
    history = root / ".ep-workflow" / "events"
    before = {p.name: p.read_bytes() for p in history.iterdir()}
    code, clean = workflow("audit-files")
    assert code == 0
    rows = clean["data"]["files"]
    assert [(r["gate"], r["finding"]) for r in rows] == [("card", "matches"), ("sheet", "matches")]
    assert rows[0]["expected_sha256"] == hashlib.sha256(b"Gate B").hexdigest()

    card.write_bytes(b"Gate A")
    (root / "sampling.csv").unlink()
    report = tmp_path / "review.csv"
    code, audit = workflow("audit-files", "--csv", str(report))
    with report.open(newline="") as stream:
        assert list(csv.reader(stream)) == [
            ["file", "finding"], [card.name, "changed"], ["sampling.csv", "missing"],
        ]
    for target in (card, root / "sampling.csv", root / "sampling.csv/report.csv", root / ".ep-workflow/workflow.json"):
        assert workflow("audit-files", "--csv", str(target))[1]["error"]["code"] == "WORKFLOW_REPORT_CONFLICT"
    assert code == cli_module.EXIT_VALIDATION
    assert audit["error"]["code"] == "WORKFLOW_FILE_MISMATCH"
    card_row, sheet_row = audit["error"]["details"]
    assert card_row["finding"] == "changed"
    assert card_row["actual_sha256"] == hashlib.sha256(b"Gate A").hexdigest()
    assert sheet_row["finding"] == "missing"
    assert sheet_row["actual_sha256"] is None

    outside = tmp_path / "other.md"
    outside.write_bytes(b"Gate B")
    card.unlink()
    card.symlink_to(outside)
    assert workflow("audit-files")[1]["error"]["details"][0]["finding"] == "outside_root"
    status = workflow("status")[1]["data"]
    assert status["all_gates_passed"] is True
    assert shlex.split(status["file_audit_command"]) == ["ep", "workflow", "audit-files", "--root", str(root)]
    assert log.read_text().splitlines() == ["checked", "checked"]
    assert before == {p.name: p.read_bytes() for p in history.iterdir()}


def test_audit_reports_unrecorded_hashes_and_non_files(tmp_path):
    from edsl.cli_commands.workflow_gates.state import audit_files

    directory = tmp_path / "figures"
    directory.mkdir()
    gate = {
        "name": "proof", "passed": True,
        "verification": {"type": "artifact", "path": directory.name},
    }
    rows = audit_files(tmp_path, [
        {**gate, "evidence": None},
        {**gate, "evidence": {"path": directory.name, "sha256": "0" * 64}},
    ])
    assert [row["finding"] for row in rows] == ["unrecorded", "not_a_file"]
    assert all(row["actual_sha256"] is None for row in rows)
