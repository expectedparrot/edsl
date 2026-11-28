import csv
import json

from click.testing import CliRunner

from edsl import Dataset, Results
from edsl.__main__ import app


def test_sql_keeps_native_text_numbers_null_and_nested_values():
    ds = Dataset(
        [
            {"scenario.site": ["07", "007", "", None]},
            {'answer."rating"': [0, 7, 10, None]},
            {"answer.tags": [["A", "C"], [], {}, None]},
        ]
    )
    rows = ds.sql(
        'SELECT [scenario.site] AS site, typeof([answer."rating"]) AS t, [answer.tags] AS tags FROM self ORDER BY rowid',
        remove_prefix=False,
    ).to_dicts()
    assert [(r["site"], r["t"]) for r in rows] == [
        ("07", "integer"),
        ("007", "integer"),
        ("", "integer"),
        (None, "null"),
    ]
    assert json.loads(rows[0]["tags"]) == ["A", "C"]
    assert rows[-1]["tags"] is None


def test_cli_preview_csv_and_failure_preserve_output(tmp_path):
    results = Results.example()
    src = tmp_path / "input.ep"
    results.git.save(src, sync_coop=False)
    original = src.read_bytes()
    runner = CliRunner()
    args = ["results", "sql", str(src)]

    def invoke(flags, code=0):
        r = runner.invoke(app, args + flags)
        assert r.exit_code == code, r.output
        return json.loads(r.output)

    qry = "SELECT [answer.how_feeling] AS feeling FROM self ORDER BY rowid"
    got = invoke(["--query", qry, "--limit", "2"])["data"]
    assert got["truncated"] and len(got["rows"]) == 2
    saved = tmp_path / "new/report.csv"
    query_file = tmp_path / "report.sql"
    query_file.write_text(qry)
    receipt = invoke(
        [
            "--query-file",
            str(query_file),
            "--output",
            str(saved),
            "--column",
            "answer.how_feeling",
        ]
    )["data"]
    with saved.open(newline="") as stream:
        assert list(csv.reader(stream)) == [
            ["feeling"],
            ["OK"],
            ["Great"],
            ["Terrible"],
            ["OK"],
        ]
    assert receipt["row_count"] == 4
    previous = saved.read_bytes()
    for bad in (
        "DELETE FROM self",
        "SELECT [answer.missing] FROM self",
        "SELECT 1 AS a,2 AS a",
    ):
        assert invoke(["--query", bad, "-o", str(saved)], 5)["status"] == "error"
        assert saved.read_bytes() == previous
    assert (
        invoke(["--query", "SELECT 1", "--query-file", str(query_file)], 2)["status"]
        == "error"
    )
    combined = "SELECT 'ZZ' AS label UNION ALL SELECT 'Total'"
    custom_order = " ORDER BY label = 'Total', label"
    failure = invoke(["--query", combined + custom_order, "-o", str(saved)], 5)
    assert "SELECT * FROM (" in failure["error"]["suggestion"]
    assert saved.read_bytes() == previous
    fixed = invoke(["--query", "SELECT * FROM (" + combined + ")" + custom_order])
    assert fixed["data"]["rows"] == [{"label": "ZZ"}, {"label": "Total"}]
    assert src.read_bytes() == original
