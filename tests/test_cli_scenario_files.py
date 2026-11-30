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
        assert receipt["error"]["details"] == [{"record": 2, "field": "proof", "path": value}]
        assert target.read_bytes() == b"keep previous output"


def test_file_input_reports_conflicts(tmp_path):
    f = tmp_path / "test.txt"
    f.write_text("valid")
    for args in [("--from-file", f, "--from-image", f), ("--from-file", f, "--file-column", "x"),
                 ("--from-file", f, "--file-key", "filename"), ("--from-file", f, "--file-key", "")]:
        code, receipt = create(*args, "-o", tmp_path / "out.ep")
        assert code == 2 and receipt["error"]["code"] == "USAGE_ERROR"


def test_verify_pdf_attachments_without_parser_or_sources(tmp_path, monkeypatch):
    import shlex
    import hashlib

    def unexpected_extraction(self):
        pytest.fail("Embedding and checking original bytes must not require a parser")

    monkeypatch.setattr(FileStore, "extract_text", unexpected_extraction)
    source = tmp_path / "proof.pdf"
    source.write_bytes(b"%PDF-1.7\r\nexample")
    manifest = tmp_path / "batch.csv"
    manifest.write_text("ticket,front\nB-3,proof.pdf\nC-1,proof.pdf\n")
    output = tmp_path / "placement set.ep"
    code, receipt = create("--from-csv", manifest, "--file-column", "front", "--id-field", "ticket", "-o", output)
    assert code == 0, receipt
    source.unlink()
    command = shlex.split(receipt["data"]["commands"]["files"])
    result = CliRunner().invoke(app, command[1:] + ["--limit", "1"])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)["data"]
    assert data["attachment_count"] == 2 and data["truncated"]
    assert data["files"] == [{
        "record": 1, "record_id": "B-3", "field": "front", "embedded": True, "name": "proof.pdf",
        "mime_type": "application/pdf", "size_bytes": 17,
        "sha256": hashlib.sha256(b"%PDF-1.7\r\nexample").hexdigest(),
    }]


def test_manifest_reports_all_bad_paths_and_rejects_symlink_escape(tmp_path):
    root = tmp_path / "batch"
    root.mkdir()
    outside = tmp_path / "private.txt"
    outside.write_text("never embed")
    try:
        (root / "elsewhere.txt").symlink_to(outside)
    except OSError:
        pytest.skip("symlinks unavailable")
    table = root / "batch.csv"
    table.write_text("ticket,front,back\nB-3,missing.pdf,elsewhere.txt\nC-1,,missing.pdf\n")
    target = tmp_path / "deliver.ep"
    code, receipt = create("--from-csv", table, "--file-column", "front", "--file-column", "back", "--id-field", "ticket", "-o", target)
    assert code == 5 and not target.exists()
    assert [(r["record_id"], r["field"]) for r in receipt["error"]["details"]] == [
        ("B-3", "front"), ("B-3", "back"), ("C-1", "front"), ("C-1", "back"),
    ]
