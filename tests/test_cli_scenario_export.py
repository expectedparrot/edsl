import json

from click.testing import CliRunner
import pytest

from edsl import ScenarioList
from edsl.__main__ import app


def source(path, rows):
    sl = ScenarioList.from_list_of_dicts(rows)
    sl.codebook = {"id": "Study identifier"}
    sl.git.save(path, sync_coop=False)


def invoke(command, *args):
    return CliRunner().invoke(app, ["scenarios", command, *map(str, args)])


@pytest.mark.parametrize("suffix", ["json", "jsonl", "ndjson"])
def test_export_every_row_and_preserve_value_types(tmp_path, suffix):
    path, dest = tmp_path / "list.ep", tmp_path / f"feed.{suffix}"
    rows = [
        {
            "id": f"{i:03}",
            "note": "É\nsecond line",
            "active": False,
            "count": 0,
            "maybe": None,
            **({"choices": []} if i % 2 else {}),
        }
        for i in range(23)
    ]
    source(path, rows)
    before = path.read_bytes()
    result = invoke("export", path, "-o", dest)
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["data"]["exported_rows"] == 23
    text = dest.read_text(encoding="utf-8")
    actual = (
        json.loads(text)
        if suffix == "json"
        else [json.loads(line) for line in text.splitlines()]
    )
    assert json.dumps(actual, sort_keys=True) == json.dumps(rows, sort_keys=True)
    assert path.read_bytes() == before


@pytest.mark.parametrize("suffix,expected", [("json", "[]\n"), ("ndjson", "")])
def test_export_empty(tmp_path, suffix, expected):
    path, dest = tmp_path / "empty.ep", tmp_path / f"empty.{suffix}"
    source(path, [])
    result = invoke("export", path, "-o", dest)
    assert result.exit_code == 0, result.output
    assert dest.read_text() == expected


def test_export_preserves_prior_output_on_invalid_value_and_rejects_source_alias(
    tmp_path,
):
    path, dest = tmp_path / "input.json", tmp_path / "feed.json"
    rows = ScenarioList.from_list_of_dicts([{"value": 2}, {"value": float("inf")}])
    path.write_text(json.dumps(rows.to_dict()))
    before = path.read_bytes()
    dest.write_text("old feed")
    result = invoke("export", path, "-o", dest)
    assert result.exit_code == 5
    assert "row 2" in json.loads(result.stdout)["error"]["message"]
    assert dest.read_text() == "old feed"
    alias = tmp_path / "alias.json"
    alias.symlink_to(path)
    assert invoke("export", path, "-o", alias).exit_code == 2
    assert path.read_bytes() == before


def test_show_retains_pagination_and_flags_incomplete_selections(tmp_path):
    path = tmp_path / "preview.ep"
    source(path, [{"id": i} for i in range(17)])
    for args, count in [((), 10), (("--offset", "15"), 2), (("--limit", "0"), 17)]:
        result = invoke("show", path, *args)
        assert result.exit_code == 0, result.output
        body = json.loads(result.stdout)
        assert len(body["data"]["rows"]) == count
        assert [w["code"] for w in body["warnings"]] == (
            ["PARTIAL_SCENARIO_ROWS"] if count < 17 else []
        )
    dest = tmp_path / "preview.json"
    result = invoke("show", path, "-o", dest)
    assert result.exit_code == 0, result.output
    assert len(json.loads(dest.read_text())) == 10
    assert json.loads(result.stdout)["warnings"][0]["code"] == "PARTIAL_SCENARIO_ROWS"


@pytest.mark.parametrize("command", ["inspect", "unpack"])
def test_export_commands_from_package_receipt_are_runnable(tmp_path, command):
    import shlex

    path = tmp_path / "desk's listings.ep"
    source(path, [{"beds": 0}])
    cli = CliRunner()
    receipt = cli.invoke(app, [command, str(path)])
    assert receipt.exit_code == 0, receipt.output
    commands = json.loads(receipt.stdout)["data"]["commands"]
    for suffix in ("json", "ndjson"):
        args = shlex.split(commands[f"export_{suffix}"])
        assert args[0] == "ep"
        exported = cli.invoke(app, args[1:])
        assert exported.exit_code == 0, exported.output
        assert json.loads(exported.stdout)["data"]["exported_rows"] == 1
        restored = json.loads(path.with_suffix(f".rows.{suffix}").read_text())
        assert restored == ([{"beds": 0}] if suffix == "json" else {"beds": 0})
