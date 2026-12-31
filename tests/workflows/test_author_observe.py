"""Native CLI observation authoring retains private, recorded state updates."""

import json

import pytest
from click.testing import CliRunner

from edsl.__main__ import app
from edsl.cli_commands.orchestration_author import compile_draft
from edsl.workflows.live import LiveWorkflow


@pytest.fixture
def draft(tmp_path):
    runner = CliRunner()
    path = tmp_path / "draft.json"
    machine = tmp_path / "machine.json"
    survey = tmp_path / "survey.ep"

    def run(*args):
        result = runner.invoke(app, list(map(str, args)))
        assert result.exit_code == 0, result.output
        return json.loads(result.output)

    run("state", "init", "--name", "Public counter", "--output", machine)
    run("state", "constant", machine, "--name", "private", "--value", '{"A":17,"B":23}')
    run(
        "state",
        "field",
        machine,
        "--name",
        "total",
        "--type",
        "number",
        "--initial",
        "0",
    )
    run(
        "state",
        "command",
        machine,
        "--name",
        "move",
        "--input",
        "amount=number(minimum=0,maximum=10)",
    )
    run(
        "state",
        "effect",
        machine,
        "--command",
        "move",
        "--set",
        "total",
        'field("total")+arg("amount")',
    )
    run(
        "state",
        "view",
        machine,
        "--field",
        'total=field("total")',
        "--field",
        'own=get(constant("private"),current("role"))',
    )
    run(
        "surveys",
        "create",
        "--question-type",
        "numerical",
        "--question-name",
        "amount",
        "--min-value",
        "0",
        "--max-value",
        "10",
        "--question-text",
        "Choose an amount.",
        "--output",
        survey,
    )
    run(
        "orchestration",
        "author",
        "init",
        "--name",
        "Observation fixture",
        "--output",
        path,
    )
    for person in ["A", "B"]:
        run(
            "orchestration",
            "author",
            "participant",
            path,
            "--name",
            person,
            "--group",
            "one",
            "--instruction",
            "Reply.",
        )
    run(
        "orchestration",
        "author",
        "step",
        path,
        "--name",
        "move",
        "--group",
        "one",
        "--survey",
        survey,
        "--private",
    )
    run(
        "orchestration",
        "author",
        "state",
        path,
        "--name",
        "shared",
        "--machine",
        f"ledger={machine}",
    )
    run(
        "orchestration",
        "author",
        "state-read",
        path,
        "--step",
        "move",
        "--state",
        "shared",
        "--machine",
        "ledger",
        "--scope",
        "one",
    )
    run(
        "orchestration",
        "author",
        "state-write",
        path,
        "--step",
        "move",
        "--state",
        "shared",
        "--machine",
        "ledger",
        "--scope",
        "one",
        "--command",
        "move",
        "--input-answer",
        "amount=amount",
    )
    return runner, path


def test_authored_observation_refreshes_and_records_display_used(draft, tmp_path):
    runner, path = draft
    source = tmp_path / "observation.txt"
    source.write_text(
        "Total {{ shared_state.ledger.total }}; own {{ shared_state.ledger.own }}"
    )
    result = runner.invoke(
        app,
        [
            "orchestration",
            "author",
            "observe",
            str(path),
            "--step",
            "move",
            "--target",
            "ledger",
            "--title",
            "Current state",
            "--text-file",
            str(source),
        ],
    )
    assert result.exit_code == 0, result.output
    # Text is captured in the draft rather than a runtime path dependency.
    source.write_text("changed")
    experiment = compile_draft(json.loads(path.read_text()))
    run = LiveWorkflow(experiment, tmp_path / "run")
    try:
        a = run.snapshot("A")["items"][0]
        b = run.snapshot("B")["items"][0]
        assert b["observation"]["text"] == "Total 0; own 23"
        assert "17" not in b["observation"]["text"]
        run.submit("A", a["id"], {"amount": 5}, observation_id=a["observation"]["id"])
        refreshed = run.snapshot("B")["items"][0]
        assert refreshed["questions"] == b["questions"]
        assert refreshed["observation"]["text"] == "Total 5; own 23"
        # The receipt records what B saw, even if the state has since advanced.
        run.submit("B", b["id"], {"amount": 2}, observation_id=b["observation"]["id"])
        accepted = run.store.submission_observation(b["id"])
        assert accepted["id"] == b["observation"]["id"]
        assert accepted["shared_state"]["ledger"] == {"total": 0, "own": 23}
        assert run.backends["shared"].snapshot("one").state["ledger"]["total"] == 7
    finally:
        run.close()


@pytest.mark.parametrize(
    "flags",
    [
        ["--target", "missing", "--text", "Text"],
        ["--target", "ledger", "--target", "ledger", "--text", "Text"],
        ["--target", "ledger", "--text", "{{ workflow.answers }}"],
        ["--target", "ledger", "--text", ""],
        ["--target", "ledger"],
    ],
)
def test_invalid_observation_does_not_change_draft(draft, flags):
    runner, path = draft
    before = path.read_bytes()
    result = runner.invoke(
        app,
        [
            "orchestration",
            "author",
            "observe",
            str(path),
            "--step",
            "move",
            "--title",
            "Current state",
            *flags,
        ],
    )
    assert result.exit_code == 5, result.output
    assert path.read_bytes() == before


def test_changing_state_cannot_be_embedded_in_frozen_questions(draft):
    runner, path = draft
    data = json.loads(path.read_text())
    data["steps"][0]["survey"]["questions"][0][
        "question_text"
    ] = "Total {{ shared_state.ledger.total }}"
    path.write_text(json.dumps(data))
    before = path.read_bytes()
    result = runner.invoke(
        app,
        [
            "orchestration",
            "author",
            "observe",
            str(path),
            "--step",
            "move",
            "--title",
            "Current state",
            "--target",
            "ledger",
            "--text",
            "Total {{ shared_state.ledger.total }}",
        ],
    )
    assert result.exit_code == 5, result.output
    assert "frozen survey" in json.loads(result.output)["error"]["message"]
    assert path.read_bytes() == before


def test_rehearsal_distinguishes_opening_and_submitted_views(draft, tmp_path):
    runner, path = draft

    def run(*args, code=0):
        result = runner.invoke(app, [str(x) for x in args])
        assert result.exit_code == code, result.output
        return json.loads(result.output)

    prefix = ("orchestration", "author")
    run(
        *prefix,
        "observe",
        path,
        "--step",
        "move",
        "--target",
        "ledger",
        "--title",
        "Current state",
        "--text",
        "Total {{ shared_state.ledger.total }}; own {{ shared_state.ledger.own }}",
    )
    for person, amount in [("A", 5), ("B", 2)]:
        run(
            *prefix,
            "case-answer",
            path,
            "--case",
            "changes",
            "--step",
            "move",
            "--participant",
            person,
            "--answer-json",
            f"amount={amount}",
        )
    for at, total in [("opening", 0), ("submission", 5)]:
        run(
            *prefix,
            "case-view",
            path,
            "--case",
            "changes",
            "--step",
            "move",
            "--participant",
            "B",
            "--machine",
            "ledger",
            "--at",
            at,
            "--equals",
            json.dumps({"total": total, "own": 23}),
        )
    result = run(*prefix, "rehearse", path, "--output", tmp_path / "success")
    assert result["data"]["rehearsals"][0]["view_checks"] == 2
    # A stale expectation and an extra hidden field must both fail.
    data = json.loads(path.read_text())
    for i, wrong in enumerate(
        [{"total": 0, "own": 23}, {"total": 5, "own": 23, "other": 17}]
    ):
        data["cases"][0]["expected_views"][1]["equals"] = wrong
        path.write_text(json.dumps(data))
        result = run(
            *prefix, "rehearse", path, "--output", tmp_path / f"wrong-{i}", code=5
        )
        assert "Incorrect submission view" in result["error"]["message"]


def test_submission_check_requires_declared_observation(draft):
    runner, path = draft
    before = path.read_bytes()
    result = runner.invoke(
        app,
        [
            "orchestration",
            "author",
            "case-view",
            str(path),
            "--case",
            "changes",
            "--step",
            "move",
            "--participant",
            "B",
            "--machine",
            "ledger",
            "--at",
            "submission",
            "--equals",
            "{}",
        ],
    )
    assert result.exit_code == 5, result.output
    assert "require a live observation" in json.loads(result.output)["error"]["message"]
    assert path.read_bytes() == before
