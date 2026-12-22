"""Native expression probes return data and never change the machine definition."""

import json

import pytest
from click.testing import CliRunner
from edsl.__main__ import app


def call(*args):
    result = CliRunner().invoke(app, list(map(str, args)))
    return result, json.loads(result.output)


@pytest.fixture
def machine(tmp_path):
    path = tmp_path / "machine.json"
    commands = [
        ["state", "init", "--name", "Probe", "--output", path],
        [
            "state",
            "field",
            path,
            "--name",
            "count",
            "--type",
            "integer(minimum=0)",
            "--initial",
            "0",
        ],
    ]
    for key, value in {
        "seed": "contest-boundary-31",
        "draw_scope": "group-1/round-1",
        "cap": 20,
    }.items():
        commands.append(
            ["state", "constant", path, "--name", key, "--value", json.dumps(value)]
        )
    for argv in commands:
        result, data = call(*argv)
        assert result.exit_code == 0, data
    return path


def test_contexts_snapshot_and_no_mutation(machine):
    before = machine.read_bytes()
    r, data = call(
        "state",
        "evaluate",
        "--file",
        machine,
        "--expression",
        '{"value":field("count")+arg("n"),"who":current("name"),"cap":constant("cap")}',
        "--inputs",
        '{"n":3}',
        "--current",
        '{"name":"Alice"}',
        "--state",
        '{"count":7}',
    )
    assert r.exit_code == 0, data
    assert data["data"] == {
        "value": {"value": 10, "who": "Alice", "cap": 20},
        "read_only": True,
        "machine": "Probe",
        "state_source": "provided",
    }
    r, data = call(
        "state", "evaluate", "--file", machine, "--expression", 'field("count")'
    )
    assert (
        r.exit_code == 0
        and data["data"]["value"] == 0
        and data["data"]["state_source"] == "initial"
    )
    assert machine.read_bytes() == before


def test_native_seeded_ticket_uses_same_keyed_stream(machine):
    expression = 'seeded_integer(constant("seed"),0,arg("total"),scope=constant("draw_scope"),key="winner")'
    for _ in range(2):
        r, data = call(
            "state",
            "evaluate",
            "--file",
            machine,
            "--expression",
            expression,
            "--inputs",
            '{"total":20}',
        )
        assert r.exit_code == 0 and data["data"]["value"] == 6, data


def test_standalone_expression_and_batch_receipt(tmp_path):
    r, data = call(
        "state", "evaluate", "--expression", 'let("x",[1,2,3],sum(local("x")))'
    )
    assert r.exit_code == 0 and data["data"] == {
        "value": 6,
        "read_only": True,
        "machine": None,
        "state_source": "empty",
    }
    path = tmp_path / "commands.jsonl"
    path.write_text(
        json.dumps(["state", "evaluate", "--expression", "at([12,8],1)"]) + "\n"
    )
    r, data = call(
        "orchestration",
        "author",
        "batch",
        "--commands",
        path,
        "--receipts",
        tmp_path / "receipts",
    )
    assert r.exit_code == 0 and data["data"]["completed"] == 1, data
    assert (
        json.loads((tmp_path / "receipts/0001.json").read_text())["data"]["value"] == 8
    )


@pytest.mark.parametrize(
    "flags",
    [
        ["--state", "{}"],
        ["--state", '{"count":-1}'],
        ["--state", '{"count":false}'],
        ["--state", '{"count":0,"extra":1}'],
        ["--inputs", "[]"],
        ["--inputs", '{"n":NaN}'],
        ["--inputs", "not json"],
        ["--current", "null"],
    ],
)
def test_bad_context_fails_without_editing(machine, flags):
    before = machine.read_bytes()
    r, data = call("state", "evaluate", "--file", machine, "--expression", "1", *flags)
    assert r.exit_code == 5 and data["error"]["code"] == "VALIDATION_ERROR", data
    assert machine.read_bytes() == before


@pytest.mark.parametrize(
    "expression",
    [
        '__import__("os").getcwd()',
        'field("missing")',
        'reduce("unregistered",[])',
        "at([],0)",
        "1/0",
    ],
)
def test_no_python_or_invalid_native_evaluation(expression):
    r, data = call("state", "evaluate", "--expression", expression)
    assert r.exit_code == 5 and data["error"]["code"] == "VALIDATION_ERROR", data


def test_state_requires_machine():
    r, data = call("state", "evaluate", "--expression", "1", "--state", "{}")
    assert r.exit_code == 5 and "requires --file" in data["error"]["message"]


def test_evaluation_retains_native_resource_limits():
    result, data = call(
        "state",
        "evaluate",
        "--expression",
        "1",
        "--inputs",
        json.dumps({"large": [0] * 10001}),
    )
    assert result.exit_code == 5 and "max_collection_items" in data["error"]["message"]
    # A failed evaluation cannot leave a resource budget active for the next call.
    result, data = call("state", "evaluate", "--expression", "2+3")
    assert result.exit_code == 0 and data["data"]["value"] == 5
