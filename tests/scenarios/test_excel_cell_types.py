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


def test_inspect_source_before_import(workbook):
    runner = CliRunner()

    def inspect(*options):
        reply = runner.invoke(app, ["inspect", str(workbook), *options])
        assert reply.exit_code == 0, reply.output
        return json.loads(reply.output)["data"]

    data = inspect()
    assert data["sheet_names"] == ["Archive", "Approved"]
    assert data["sheets"][0]["sample"] == []
    selected, = inspect("--sheet", "approved", "--sample", "1")["sheets"]
    assert selected["name"] == "Approved"
    assert selected["headers"] == ["badge", "depot", "hours", "visit", "comment"]
    assert selected["sample"] == [["07", "NA", 7.5, 1, None]]
    assert all(sheet["sample"] == [] for sheet in inspect("--sample", "0")["sheets"])
    error = runner.invoke(app, ["inspect", str(workbook), "--sheet", "other"])
    assert error.exit_code == 2
    assert json.loads(error.output)["error"]["details"][0]["sheet_names"] == data["sheet_names"]


def test_preview_lists_every_worksheet_and_can_select_beyond_the_default_page(tmp_path):
    book = openpyxl.Workbook()
    for index in range(11):
        book.create_sheet(f"Stop {index}")
    book["Stop 10"].append(["late"])
    path = tmp_path / "many.xlsx"
    book.save(path)
    args = ["inspect", str(path)]
    preview = json.loads(CliRunner().invoke(app, args).output)["data"]
    assert len(preview["sheet_names"]) == 12
    assert len(preview["sheets"]) == 10
    selected = json.loads(CliRunner().invoke(app, args + ["--sheet", "Stop 10"]).output)["data"]
    assert selected["sheets"] == [{"name": "Stop 10", "headers": ["late"], "sample": []}]


@pytest.mark.parametrize("name_field", ["Badge", "badge"])
def test_excel_badge_padding_precedes_uniqueness_and_preserves_traits(tmp_path, name_field):
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Staff"
    sheet.append(["Badge", "hours"])
    for badge, fmt, hours in [(7, "000", 4.5), (7, "00", 0), ("NA", "@", 8), (1000, "000", 1)]:
        sheet.append([badge, hours])
        sheet.cell(sheet.max_row, 1).number_format = fmt
    source = tmp_path / "staff.xlsx"
    book.save(source)
    path = tmp_path / "north.ep"
    args = ["agents", "create", "--from-xlsx", str(source), "--sheet", "staff",
            "--name-field", name_field, "--excel-name-padding", "--require-unique-names"]
    runner = CliRunner()
    result = runner.invoke(app, args + ["--output", str(path)])
    assert result.exit_code == 0, result.output
    agents = AgentList.git.load(path, sync_coop=False)
    assert agents.names == ["007", "07", "NA", "1000"]
    assert [a.traits["hours"] for a in agents] == [4.5, 0, 8, 1]
    saved = path.read_bytes()

    raw = [a for a in args if a != "--excel-name-padding"]
    result = runner.invoke(app, raw + ["--check-only"])
    assert result.exit_code == 5
    assert "shows '007'" in json.loads(result.output)["error"]["suggestion"]
    sheet["A3"] = 8
    book.save(source)
    result = runner.invoke(app, raw + ["--check-only"])
    assert result.exit_code == 0
    assert "shows '007'" in json.loads(result.output)["warnings"][0]

    sheet["A3"] = 7
    sheet.append(["007", 12])
    book.save(source)
    result = runner.invoke(app, args + ["--output", str(path)])
    assert result.exit_code == 5
    duplicate, = json.loads(result.output)["error"]["details"][0]["duplicate_names"]
    assert duplicate == {"name": "007", "records": [1, 5], "excel_rows": [2, 6]}
    assert path.read_bytes() == saved


@pytest.mark.parametrize("value,fmt", [(7, '"ID-"000'), (7.5, "000"), ("=2+5", "000")])
def test_unsupported_excel_badge_reports_row_before_saving(tmp_path, value, fmt):
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.append(["Badge", "hours"])
    sheet.append([value, 10])
    sheet["A2"].number_format = fmt
    source = tmp_path / "staff.xlsx"
    book.save(source)
    path = tmp_path / "panel.ep"
    result = CliRunner().invoke(app, [
        "agents", "create", "--from-xlsx", str(source), "--name-field", "Badge",
        "--excel-name-padding", "--output", str(path),
    ])
    assert result.exit_code == 5, result.output
    assert "row 2" in json.loads(result.output)["error"]["message"]
    assert not path.exists()


def test_badge_import_reads_past_stale_worksheet_dimensions(workbook, tmp_path):
    from zipfile import ZipFile

    copied = tmp_path / "stale-range.xlsx"
    with ZipFile(workbook) as source, ZipFile(copied, "w") as target:
        for entry in source.infolist():
            data = source.read(entry)
            if entry.filename == "xl/worksheets/sheet2.xml":
                assert b'<dimension ref="A1:E3"' in data
                data = data.replace(b'<dimension ref="A1:E3"', b'<dimension ref="A1:A1"')
            target.writestr(entry, data)
    path = tmp_path / "panel.ep"
    result = CliRunner().invoke(app, [
        "agents", "create", "--from-xlsx", str(copied), "--sheet", "Approved",
        "--name-field", "visit", "--excel-name-padding", "--output", str(path),
    ])
    assert result.exit_code == 0, result.output
    assert AgentList.git.load(path, sync_coop=False).names[0] == "001"
