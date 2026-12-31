"""Published state syntax matches the parser and executable native semantics."""

import json
import pytest
from click.testing import CliRunner
from edsl.__main__ import app
from edsl.cli_commands.state_syntax import catalog, POSITIONAL
from edsl.sharedstate.expression_syntax import (
    parse_expression,
    OPERATORS,
    CONSTRUCTORS,
    TYPES,
)
from edsl.sharedstate.capabilities import REDUCERS
from edsl.sharedstate.dsl_runtime import Runtime


def test_catalog_lists_installed_vocabulary_and_does_not_accept_unknown_names():
    runner = CliRunner()
    result = runner.invoke(app, ["state", "syntax"])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)
    assert data["status"] == "ok" and data["warnings"] == []
    rows = data["data"]["entries"]
    assert {r["name"] for r in rows if r["kind"] == "reducer"} == REDUCERS
    assert {r["name"] for r in rows if r["kind"] == "type"} == set(TYPES)
    assert OPERATORS == set(POSITIONAL)
    assert set(CONSTRUCTORS) <= {r["name"] for r in rows if r["kind"] == "expression"}
    result = runner.invoke(app, ["state", "syntax", "--name", "merge_maps"])
    assert result.exit_code == 2
    assert json.loads(result.output)["error"]["code"] == "USAGE_ERROR"


@pytest.mark.parametrize(
    "row",
    [r for r in catalog() if "example" in r],
    ids=lambda r: r["kind"] + ":" + r["name"],
)
def test_catalog_examples_compile(row):
    parse_expression(row["example"], type_only=row["kind"] == "type")


@pytest.mark.parametrize(
    "name,expected",
    [
        ("get", 12),
        ("at", 8),
        ("first", None),
        ("let", 12),
        ("map_items", {"A": 24}),
        ("map_sequence", [24, 16]),
        ("choose", None),
        ("minimum", 8),
        ("maximum", 12),
        ("sort_records", [{"bid": 12, "slot": "A"}, {"bid": 8, "slot": "B"}]),
    ],
)
def test_lookup_and_ranking_examples_execute(name, expected):
    result = CliRunner().invoke(app, ["state", "syntax", "--name", name])
    assert result.exit_code == 0, result.output
    row = json.loads(result.output)["data"]["entries"][0]
    assert Runtime().evaluate(parse_expression(row["example"]), {}) == expected


def test_catalog_filters_type_and_expression_constructors_with_same_name():
    for kind in ["expression", "type"]:
        result = CliRunner().invoke(
            app, ["state", "syntax", "--name", "record", "--kind", kind]
        )
        rows = json.loads(result.output)["data"]["entries"]
        assert len(rows) == 1 and rows[0]["kind"] == kind
    result = CliRunner().invoke(
        app, ["state", "syntax", "--name", "at", "--kind", "type"]
    )
    assert result.exit_code == 2


def test_syntax_discovery_can_be_recorded_inside_local_construction_batch(tmp_path):
    plan = tmp_path / "commands.jsonl"
    plan.write_text(json.dumps(["state", "syntax", "--name", "get"]) + "\n")
    receipts = tmp_path / "receipts"
    result = CliRunner().invoke(
        app,
        [
            "orchestration",
            "author",
            "batch",
            "--commands",
            str(plan),
            "--receipts",
            str(receipts),
        ],
    )
    assert result.exit_code == 0, result.output
    envelope = json.loads((receipts / "0001.json").read_text())
    assert envelope["status"] == "ok"
    assert envelope["data"]["entries"][0]["syntax"] == "get(mapping, key, default=null)"
