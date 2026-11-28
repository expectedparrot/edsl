import json

import pytest
from click.testing import CliRunner

from edsl import AgentList, ScenarioList
from edsl.__main__ import app
from edsl.scenarios.exceptions import ScenarioError

pd = pytest.importorskip("pandas")
openpyxl = pytest.importorskip("openpyxl")


@pytest.fixture
def workbook(tmp_path):
    path = tmp_path / "dispatch.xlsx"
    book = openpyxl.Workbook()
    book.active.title = "Archive"
    book.active.append(["old"])
    sheet = book.create_sheet("Approved")
    sheet.append(["badge", "depot", "hours", "visit", "comment"])
    sheet.append(["07", "NA", 7.5, 1, None])
    sheet.append(["007", "N/A", 0, 2, "NA"])
    sheet["D2"].number_format = "000"
    book.save(path)
    return path


@pytest.mark.parametrize("command,cls", [("agents", AgentList), ("scenarios", ScenarioList)])
def test_cli_xlsx_preserves_source_cells_in_saved_objects(workbook, tmp_path, command, cls):
    path = tmp_path / f"{command}.ep"
    args = [command, "create", "--from-xlsx", str(workbook), "--sheet", "approved", "--output", str(path)]
    if command == "agents":
        args.extend(["--name-field", "badge"])
    reply = CliRunner().invoke(app, args)
    assert reply.exit_code == 0, reply.output
    assert json.loads(reply.output)["status"] == "ok"
    rows = cls.git.load(path, sync_coop=False)
    if command == "agents":
        assert [row.name for row in rows] == ["07", "007"]
        rows = [row.traits for row in rows]
    else:
        assert [row["badge"] for row in rows] == ["07", "007"]
    assert [row["depot"] for row in rows] == ["NA", "N/A"]
    assert [row["hours"] for row in rows] == [7.5, 0]
    assert rows[0]["visit"] == 1
    assert pd.isna(rows[0]["comment"])
    assert rows[1]["comment"] == "NA"


def test_explicit_pandas_options_and_codebook(workbook):
    rows = ScenarioList.from_source(
        "excel", str(workbook), sheet_name="Approved", use_codebook=True,
        dtype={"badge": int}, keep_default_na=True, skip_rows=[1],
    )
    assert len(rows) == 1
    assert rows.codebook["col_0"] == "badge"
    assert rows[0]["col_0"] == 7
    assert pd.isna(rows[0]["col_1"])


@pytest.mark.parametrize("requested", [None, "missing"])
def test_ambiguous_or_missing_sheet_names_are_actionable(workbook, requested):
    with pytest.raises(ScenarioError, match="Available sheets: 'Archive', 'Approved'"):
        ScenarioList.from_source("excel", str(workbook), sheet_name=requested)
