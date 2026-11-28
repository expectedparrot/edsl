import base64
import json
from pathlib import Path

from click.testing import CliRunner
import pytest

from edsl import FileStore, ScenarioList
from edsl.__main__ import app


def create(*args):
    result = CliRunner().invoke(app, ["scenarios", "create", *map(str, args)])
    envelope = json.loads(result.output)
    return result.exit_code, envelope


@pytest.mark.parametrize("content", [b"", b"first\r\nsecond\rthird\n", b"\xff\xfe\x00"])
def test_file_input_round_trips_exact_bytes(tmp_path, content):
    source = tmp_path / "source.dat"
    source.write_bytes(content)
    target = tmp_path / "data.ep"
    code, receipt = create("--from-file", source, "--file-key", "document", "-o", target)
    assert code == 0, receipt
    source.unlink()
    row, = ScenarioList.git.load(target, sync_coop=False)
    assert row["filename"] == str(source)
    file = row["document"]
    assert isinstance(file, FileStore)
    assert base64.b64decode(file.base64_string) == content
    assert Path(file.write(str(tmp_path / "copy.dat"))).read_bytes() == content
    temp = Path(file.to_tempfile())
    try:
        assert temp.read_bytes() == content
    finally:
        temp.unlink()


@pytest.mark.parametrize("source", ["csv", "xlsx"])
def test_table_file_columns_follow_rows_and_preserve_other_fields(tmp_path, source):
    values = [("A", "blue/proof.txt", "amber/proof.txt"), ("C", "amber/proof.txt", "blue/proof.txt"),
              ("B", "blue/proof.txt", "amber/proof.txt")]
    directory = tmp_path / "handoff"
    directory.mkdir()
    for folder in ("blue", "amber"):
        (directory / folder).mkdir()
        (directory / folder / "proof.txt").write_bytes(folder.encode())
    table = directory / ("items." + source)
    rows = [("visit", "artwork", "comparison"), *values]
    if source == "csv":
        import csv
        with table.open("w", newline="") as stream:
            csv.writer(stream).writerows(rows)
    else:
        from openpyxl import Workbook
        workbook = Workbook()
        for row in rows:
            workbook.active.append(row)
        workbook.save(table)
    target = tmp_path / "data.ep"
    code, receipt = create("--from-" + source, table, "--file-column", "artwork",
                           "--file-column", "comparison", "-o", target)
    assert code == 0, receipt
    for visit, expected in zip(ScenarioList.git.load(target, sync_coop=False), values, strict=True):
        assert visit["visit"] == expected[0]
        assert [visit[k].open().read() for k in ("artwork", "comparison")] == [p.split("/")[0] for p in expected[1:]]


def test_failed_manifest_preserves_existing_output(tmp_path):
    folder = tmp_path / "handoff"
    folder.mkdir()
    (folder / "good.txt").write_text("first")
    table = folder / "sheet.csv"
    target = tmp_path / "old.ep"
    target.write_bytes(b"keep previous output")
    for value in ["missing.txt", "../old.ep", str(target)]:
        table.write_text("proof,label\ngood.txt,valid\n" + value + ",invalid\n")
        code, receipt = create("--from-csv", table, "--file-column", "proof", "-o", target)
        assert code == 5, receipt
        assert "Record 2" in receipt["error"]["message"]
        assert value in receipt["error"]["message"]
        assert target.read_bytes() == b"keep previous output"


def test_file_input_reports_conflicts(tmp_path):
    f = tmp_path / "test.txt"
    f.write_text("valid")
    for args in [("--from-file", f, "--from-image", f), ("--from-file", f, "--file-column", "x"),
                 ("--from-file", f, "--file-key", "filename"), ("--from-file", f, "--file-key", "")]:
        code, receipt = create(*args, "-o", tmp_path / "out.ep")
        assert code == 2 and receipt["error"]["code"] == "USAGE_ERROR"
