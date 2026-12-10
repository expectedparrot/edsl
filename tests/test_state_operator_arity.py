"""Malformed primitive calls fail at authoring, before a machine is changed."""

import json

import pytest
from click.testing import CliRunner

from edsl.__main__ import app
from edsl.sharedstate.expression_syntax import parse_expression
from edsl.sharedstate.dsl_runtime import Runtime


@pytest.mark.parametrize(
    "source",
    [
        "minimum([2,3])",
        "minimum()",
        'get({},"key",0,1)',
        "at([1])",
        "values({},12)",
        'put_value({},"key")',
        "contains([])",
    ],
)
def test_invalid_operator_arity_is_rejected_during_parsing(source):
    with pytest.raises(ValueError, match="argument"):
        parse_expression(source)


@pytest.mark.parametrize(
    "source,expected",
    [
        ("minimum(12,8)", 8),
        ("minimum(12,8,3)", 3),
        ("maximum([12,8])", 12),
        ('get({},"key")', None),
        ('get({},"key",5)', 5),
        ("first([],null)", None),
        ('concat("a","b","c")', "abc"),
    ],
)
def test_existing_scalar_and_default_forms_keep_their_meaning(source, expected):
    assert Runtime().evaluate(parse_expression(source), {}) == expected


def test_bad_minimum_effect_does_not_mutate_saved_machine(tmp_path):
    runner = CliRunner()
    path = tmp_path / "machine.json"
    for command in [
        ["state", "init", "--name", "Arity check", "--output", str(path)],
        [
            "state",
            "field",
            str(path),
            "--name",
            "price",
            "--type",
            "number",
            "--initial",
            "0",
        ],
        ["state", "command", str(path), "--name", "settle"],
    ]:
        result = runner.invoke(app, command)
        assert result.exit_code == 0, result.output
    before = path.read_bytes()
    result = runner.invoke(
        app,
        [
            "state",
            "effect",
            str(path),
            "--command",
            "settle",
            "--set",
            "price",
            "minimum([2,3])",
        ],
    )
    assert result.exit_code == 5, result.output
    envelope = json.loads(result.output)
    assert envelope["status"] == "error" and "minimum" in envelope["error"]["message"]
    assert "argument" in envelope["error"]["message"]
    assert path.read_bytes() == before
