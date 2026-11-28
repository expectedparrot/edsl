import csv
import json

import pytest
from click.testing import CliRunner

from edsl import Results
from edsl.__main__ import app


def saved(tmp_path, rows):
    data = Results.example().to_dict()
    records = []
    for group, value in rows:
        row = dict(data["data"][0])
        row["scenario"] = {**row["scenario"], "site": group}
        row["answer"] = {"choice": value}
        records.append(row)
    data["data"] = records
    path = tmp_path / "study.ep"
    Results.from_dict(data).git.save(path)
    return path


def run(path, *args, success=True):
    result = CliRunner().invoke(
        app,
        ["results", "rate", str(path), "--column", "answer.choice", *map(str, args)],
    )
    assert (result.exit_code == 0) == success, result.output
    return json.loads(result.output)


def test_csv_rates_include_unanswered_and_preserve_codes(tmp_path):
    path = saved(
        tmp_path, [("01", None), ("1", "No"), ("07", "Yes"), ("07", "No"), ("07", None)]
    )
    out = tmp_path / "report.csv"
    original = path.read_bytes()
    receipt = run(
        path, "--value", "Yes", "--group-by", "scenario.site", "--output", out
    )["data"]
    assert receipt["group_count"] == 3
    with out.open(newline="") as source:
        assert list(csv.reader(source)) == [
            ["scenario.site", "total", "answered", "matched", "percent"],
            ["01", "1", "0", "0", ""],
            ["1", "1", "1", "0", "0.0"],
            ["07", "3", "2", "1", "50.0"],
        ]
    assert path.read_bytes() == original
    previous = out.read_bytes()
    result = run(
        path, "--value", "Yes", "--group-by", "scenario.oops", "-o", out, success=False
    )
    assert (
        "scenario.oops" in result["error"]["message"] and out.read_bytes() == previous
    )


@pytest.mark.parametrize(
    ("flags", "matched"),
    [(("--value", "01"), 1), (("--value-json", "1"), 2), (("--value-json", "true"), 1)],
)
def test_checkbox_duplicates_nulls_and_value_types(tmp_path, flags, matched):
    path = saved(
        tmp_path, [("A", [1, 1]), ("A", ["01", True]), ("A", None), ("A", []), ("A", 1)]
    )
    (row,) = run(path, *flags)["data"]["rows"]
    assert row == {
        "total": 5,
        "answered": 4,
        "matched": matched,
        "percent": 25 * matched,
    }
    assert (
        run(
            path,
            *flags,
            "--filter",
            "scenario.site == 'absent'",
            "--group-by",
            "scenario.site"
        )["data"]["rows"]
        == []
    )


def test_results_discovery_includes_rates():
    runner = CliRunner()
    inventory = runner.invoke(app, ["results"])
    assert "rate" in json.loads(inventory.output)["data"]["commands"]
    help_text = runner.invoke(app, ["results", "--help"]).output
    assert "ep results rate results.ep" in help_text


def test_select_and_label_report_columns(tmp_path):
    path = saved(tmp_path, [("01", None), ("02", "Yes")])
    out = tmp_path / "rates.csv"
    args = ("--value", "Yes", "--group-by", "scenario.site", "--output", out)
    run(
        path,
        *args,
        "--report-column",
        "percent",
        "Yes (%)",
        "--report-column",
        "scenario.site",
        "Site code"
    )
    with out.open(newline="") as f:
        assert list(csv.reader(f)) == [
            ["Yes (%)", "Site code"],
            ["", "01"],
            ["100.0", "02"],
        ]
    before = out.read_bytes()
    run(path, *args, "--report-column", "oops", "Site", success=False)
    run(
        path,
        *args,
        "--report-column",
        "percent",
        "Same",
        "--report-column",
        "answered",
        "Same",
        success=False
    )
    assert out.read_bytes() == before


def test_nonfinite_target_cannot_produce_invalid_json(tmp_path):
    path = saved(tmp_path, [("1", 1)])
    for value in ("NaN", "1e999"):
        assert (
            run(path, "--value-json", value, success=False)["error"]["code"]
            == "USAGE_ERROR"
        )
