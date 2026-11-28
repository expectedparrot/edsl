import json

import pytest
from click.testing import CliRunner

from edsl import AgentList, ScenarioList
from edsl.__main__ import app


def invoke(*args, code=0):
    result = CliRunner().invoke(app, list(map(str, args)))
    assert result.exit_code == code, result.output
    return json.loads(result.stdout)


@pytest.mark.parametrize("command", ["inspect", "agents", "scenarios"])
@pytest.mark.parametrize("last,actual", [("003,North,Depot,Day", 4), ("003,North", 2)])
def test_rejects_partial_rosters_after_multiline_fields(
    tmp_path, command, last, actual
):
    source = tmp_path / "vendor.csv"
    source.write_bytes(
        ('id,site,shift\r\n007,"Market\r\nSquare",Day\r\n\r\n' + last + "\r\n").encode()
    )
    out = tmp_path / "previous.ep"
    out.write_bytes(b"previous file")
    args = (
        ["inspect", source, "--sample", "0"]
        if command == "inspect"
        else [command, "create", "--from-csv", source, "--output", out]
    )
    err = invoke(*args, code=5)["error"]
    assert err["code"] == "INVALID_CSV"
    assert ("which column is missing" if actual < 3 else "unquoted comma") in err["suggestion"]
    assert err["details"] == [
        {
            "path": str(source),
            "record": 2,
            "start_line": 5,
            "end_line": 5,
            "expected_fields": 3,
            "actual_fields": actual,
        }
    ]
    assert out.read_bytes() == b"previous file"


def test_inspection_and_list_imports_agree_on_all_valid_records(tmp_path):
    src = tmp_path / "addresses.csv"
    src.write_bytes(
        (
            'id,site,shift\r\n007,"Museum, East",\r\n07,"Books ""and""\r\nMaps",Night\r\n'
        ).encode("utf-8-sig")
    )
    rows = [["007", "Museum, East", ""], ["07", 'Books "and"\r\nMaps', "Night"]]
    view = invoke("inspect", src, "--sample", 10)["data"]
    assert view == {
        "path": str(src),
        "format": "csv",
        "headers": ["id", "site", "shift"],
        "row_count": 2,
        "column_count": 3,
        "sample": rows,
    }
    assert invoke("inspect", src, "--sample", 0)["data"]["sample"] == []
    for name, cls in (("agents", AgentList), ("scenarios", ScenarioList)):
        path = tmp_path / (name + ".ep")
        invoke(name, "create", "--from-csv", src, "--output", path)
        obj = cls.git.load(path, sync_coop=False)
        stored = [r.traits if name == "agents" else r for r in obj]
        assert [[r[k] for k in view["headers"]] for r in stored] == rows


def test_csv_parser_errors_and_legacy_python_import(tmp_path):
    src = tmp_path / "notes.csv"
    src.write_text('code,note\n1,"unterminated\nstill open')
    err = invoke("inspect", src, code=5)["error"]
    assert err["details"] == [
        {"path": str(src), "record": 1, "start_line": 2, "end_line": 3}
    ]
    src.write_text("code,note\n07,Good\ninvalid\n")
    with pytest.warns(UserWarning, match="Skipping row"):
        assert len(ScenarioList.from_source("csv", str(src))) == 1


def test_bad_record_preview_is_bounded_and_optional(tmp_path):
    source = tmp_path / "handoff.csv"
    source.write_text("id,name\n007," + "x" * 300 + ",extra" * 20 + "\n")
    (detail,) = invoke("inspect", source, code=5)["error"]["details"]
    assert detail["header_preview"] == ["id", "name"]
    assert detail["actual_fields"] == 22
    assert detail["fields_preview"][0] == "007"
    assert len(detail["fields_preview"]) == 12
    assert len(detail["fields_preview"][1]) == 100
    (detail,) = invoke("inspect", source, "--sample", "0", code=5)["error"]["details"]
    assert "fields_preview" not in detail
