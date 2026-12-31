"""Native construction repetition expands data, retaining ordinary CLI semantics."""

import json
from pathlib import Path

from click.testing import CliRunner
import pytest

from edsl.__main__ import app
from edsl.cli_commands.construction_plan import definitions, expand, interpolate


def run(tmp_path, nodes, *args):
    source = tmp_path / "commands.jsonl"
    source.write_text("\n".join(json.dumps(n) for n in nodes) + "\n")
    result = CliRunner().invoke(
        app,
        [
            "orchestration",
            "author",
            "batch",
            "--commands",
            str(source),
            *map(str, args),
        ],
    )
    return result, json.loads(result.output)


def test_literal_single_pass_interpolation_and_legacy_arrays():
    text = "$(touch nope) `date` {{ participant.name }} @{value} @@{missing}"
    assert (
        interpolate(text, {"value": "@{missing}"})
        == "$(touch nope) `date` {{ participant.name }} @{missing} @{missing}"
    )
    assert interpolate(text, {}) == text
    assert (
        interpolate("@{value}", {"value": {"choice": ["a", 2]}})
        == '{"choice": ["a", 2]}'
    )
    assert definitions(['text="$(touch nope)"', "flag=false"]) == {
        "text": "$(touch nope)",
        "flag": False,
    }


@pytest.mark.parametrize(
    "bindings", [["x=NaN"], ["x=Infinity"], ["x=1", "x=2"], ["a.b=1"], ["x=no"]]
)
def test_invalid_bindings(bindings):
    with pytest.raises(ValueError):
        definitions(bindings)


@pytest.mark.parametrize(
    "node",
    [
        {"repeat": "r", "over": [], "commands": [["state", "inspect"]]},
        {
            "repeat": "r",
            "over": {"range": [1, True]},
            "commands": [["state", "inspect"]],
        },
        {
            "repeat": "r",
            "over": {"range": [1, 10**30]},
            "commands": [["state", "inspect"]],
        },
        {"repeat": "r", "over": {"binding": 1}, "commands": [["state", "inspect"]]},
        {"repeat": "r", "over": [1], "commands": [["state", "inspect", "@{typo}"]]},
        {
            "repeat": "r",
            "over": [1],
            "commands": [
                {"repeat": "r", "over": [2], "commands": [["state", "inspect"]]}
            ],
        },
        {
            "repeat": "r",
            "over": [1],
            "commands": [{"if": "r.value", "then": [["state", "inspect"]]}],
        },
        {"repeat": "r", "over": [1], "commands": [["run", "paid-job.ep"]]},
        {
            "repeat": "r",
            "over": [1],
            "commands": [["orchestration", "author", "batch", "x"]],
        },
    ],
)
def test_expansion_preflight_precedes_all_writes(tmp_path, node):
    target = tmp_path / "absent.json"
    result, data = run(
        tmp_path,
        [["state", "init", "--name", "First", "--output", str(target)], node],
        "--receipts",
        tmp_path / "receipts",
    )
    assert result.exit_code == 2, result.output
    assert data["error"]["code"] == "USAGE_ERROR"
    assert not target.exists() and not (tmp_path / "receipts").exists()


def test_expansion_budget_and_depth(monkeypatch):
    import edsl.cli_commands.construction_plan as plan

    monkeypatch.setattr(plan, "MAX_EXPANSION", 5)
    node = {
        "repeat": "r",
        "over": [1, 2, 3],
        "commands": [["state", "inspect"], ["state", "inspect"]],
    }
    with pytest.raises(ValueError, match="exceeds 5"):
        list(expand([node]))
    monkeypatch.setattr(plan, "MAX_EXPANSION", 100)
    monkeypatch.setattr(plan, "MAX_DEPTH", 1)
    node = {
        "repeat": "r",
        "over": [1],
        "commands": [{"if": "r.first", "then": [["state", "inspect"]]}],
    }
    with pytest.raises(ValueError, match="nesting exceeds"):
        list(expand([node]))


def test_expand_only_can_be_reviewed_then_executed(tmp_path):
    nodes = [
        {
            "repeat": "g",
            "over": {"binding": "groups"},
            "commands": [
                [
                    "state",
                    "init",
                    "--name",
                    "Ledger @{g.value}",
                    "--output",
                    "@{out}/@{g.value}.json",
                ]
            ],
        }
    ]
    expanded = tmp_path / "expanded.jsonl"
    result, data = run(
        tmp_path,
        nodes,
        "--define",
        'groups=["a","b"]',
        "--define",
        f"out={json.dumps(str(tmp_path))}",
        "--expand-only",
        expanded,
    )
    assert result.exit_code == 0, result.output
    assert data["data"]["executed"] is False
    assert not (tmp_path / "a.json").exists()
    result, _ = run(
        tmp_path,
        nodes,
        "--define",
        'groups=["a","b"]',
        "--define",
        f"out={json.dumps(str(tmp_path))}",
        "--expand-only",
        expanded,
    )
    assert result.exit_code == 2  # Never replace an earlier reviewed expansion.
    result = CliRunner().invoke(
        app,
        [
            "orchestration",
            "author",
            "batch",
            "--commands",
            str(expanded),
            "--receipts",
            str(tmp_path / "receipts"),
        ],
    )
    assert result.exit_code == 0, result.output
    assert (tmp_path / "a.json").exists() and (tmp_path / "b.json").exists()


def test_two_groups_three_rounds_shared_state_and_native_rehearsal(tmp_path):
    # A complete mechanism built from local commands, including state scope,
    # first/later dependencies and final accounting checks.
    d, m, q = ["@{out}/" + name for name in ("draft.json", "state.json", "survey.ep")]

    def author(command, *args):
        return ["orchestration", "author", command, d, *args]

    step = "g@{g.value}-r@{r.value}"
    nodes = [
        ["state", "init", "--name", "Counter", "--output", m],
        ["state", "field", m, "--name", "total", "--type", "number", "--initial", "0"],
        ["state", "command", m, "--name", "add", "--input", "amount=number"],
        [
            "state",
            "effect",
            m,
            "--command",
            "add",
            "--set",
            "total",
            'field("total")+arg("amount")',
        ],
        ["state", "view", m, "--field", 'total=field("total")'],
        [
            "surveys",
            "create",
            "--question-type",
            "numerical",
            "--question-name",
            "amount",
            "--question-text",
            "Current total: {{ shared_state.ledger.total }}. Add an amount.",
            "--no-include-comment",
            "--output",
            q,
        ],
        [
            "orchestration",
            "author",
            "init",
            "--name",
            "Repeated accounting",
            "--output",
            d,
        ],
        author("state", "--name", "counter", "--machine", "ledger=" + m),
        {
            "repeat": "g",
            "over": [1, 2],
            "commands": [
                author(
                    "participant",
                    "--name",
                    "p@{g.value}",
                    "--group",
                    "g@{g.value}",
                    "--instruction",
                    "Follow the instructions.",
                ),
                {
                    "repeat": "r",
                    "over": {"range": [1, 4]},
                    "commands": [
                        {
                            "if": "r.first",
                            "then": [
                                author(
                                    "step",
                                    "--name",
                                    step,
                                    "--participant",
                                    "p@{g.value}",
                                    "--survey",
                                    q,
                                )
                            ],
                            "else": [
                                author(
                                    "step",
                                    "--name",
                                    step,
                                    "--participant",
                                    "p@{g.value}",
                                    "--survey",
                                    q,
                                    "--after",
                                    "g@{g.value}-r@{r.previous}",
                                )
                            ],
                        },
                        author(
                            "state-read",
                            "--step",
                            step,
                            "--state",
                            "counter",
                            "--machine",
                            "ledger",
                            "--scope",
                            "g@{g.value}",
                        ),
                        author(
                            "state-write",
                            "--step",
                            step,
                            "--state",
                            "counter",
                            "--machine",
                            "ledger",
                            "--scope",
                            "g@{g.value}",
                            "--command",
                            "add",
                            "--input-answer",
                            "amount=amount",
                        ),
                        author(
                            "case-answer",
                            "--case",
                            "sum",
                            "--step",
                            step,
                            "--participant",
                            "p@{g.value}",
                            "--answer-json",
                            "amount=@{r.value}",
                        ),
                        author(
                            "case-event",
                            "--case",
                            "sum",
                            "--step",
                            step,
                            "--participant",
                            "p@{g.value}",
                            "--status",
                            "applied",
                        ),
                    ],
                },
                author(
                    "case-state",
                    "--case",
                    "sum",
                    "--state",
                    "counter",
                    "--machine",
                    "ledger",
                    "--scope",
                    "g@{g.value}",
                    "--field",
                    "total=6",
                ),
            ],
        },
        author("build", "--output", "@{out}/experiment.json"),
        author("rehearse", "--output", "@{out}/rehearsals"),
    ]
    result, data = run(
        tmp_path,
        nodes,
        "--define",
        f"out={json.dumps(str(tmp_path))}",
        "--receipts",
        tmp_path / "receipts",
    )
    assert result.exit_code == 0, result.output
    rehearsal = json.loads((tmp_path / "rehearsals/sum/rehearsal.json").read_text())
    assert rehearsal["completed_items"] == 6
    assert rehearsal["state_checks"] == 2 and rehearsal["event_checks"] == 6
    workflow = json.loads((tmp_path / "experiment.json").read_text())["workflow"]
    assert len(workflow["steps"]) == 6
    assert [s["after"] for s in workflow["steps"]] == [
        [],
        ["g1-r1"],
        ["g1-r2"],
        [],
        ["g2-r1"],
        ["g2-r2"],
    ]
