import json

import pytest

from click.testing import CliRunner

from edsl import Scenario, ScenarioList
from edsl.__main__ import app


def invoke(*args, code=0):
    result = CliRunner().invoke(app, ["scenarios", *map(str, args)])
    assert result.exit_code == code, result.output
    return json.loads(result.output)


def test_long_wide_roundtrip_and_duplicate_diagnostic(tmp_path):
    source, long, wide = [
        tmp_path / f"{name}.ep" for name in ("source", "long", "wide")
    ]
    rows = [
        {"badge": "007", "shift": "pm", "after": None, "before": 0, "note": "private"},
        {"badge": "7", "shift": "pm", "after": 2, "before": 3, "note": ""},
    ]
    ScenarioList([Scenario(row) for row in rows]).git.save(source, sync_coop=False)
    args = [
        "--id",
        "badge",
        "--id",
        "shift",
        "--name-column",
        "visit",
        "--value-column",
        "score",
    ]
    assert (
        invoke(
            "unpivot",
            source,
            *args,
            "--value",
            "before",
            "--value",
            "after",
            "-o",
            long,
        )["data"]["scenario_count"]
        == 4
    )
    reads = ScenarioList.git.load(long, sync_coop=False)
    assert [(r["visit"], r["score"]) for r in reads] == [
        ("before", 0),
        ("after", None),
        ("before", 3),
        ("after", 2),
    ]
    del reads[2]
    reads.git.save(long, sync_coop=False)
    invoke("pivot", long, *args, "-o", wide)
    assert [dict(r) for r in ScenarioList.git.load(wide, sync_coop=False)] == [
        {"badge": "007", "shift": "pm", "before": 0, "after": None},
        {"badge": "7", "shift": "pm", "before": None, "after": 2},
    ]
    reads.append(Scenario(dict(reads[0], score=7)))
    reads.git.save(long, sync_coop=False)
    previous = wide.read_bytes()
    failure = invoke("pivot", long, *args, "-o", wide, code=5)["error"]
    assert failure["code"] == "DUPLICATE_PIVOT_CELL"
    assert failure["details"] == [
        dict(
            identifiers={"badge": "007", "shift": "pm"},
            field="before",
            rows=[1, 4],
            values=[0, 7],
        )
    ]
    assert invoke("pivot", long, *args, "--check-only", code=5)["error"] == failure
    assert wide.read_bytes() == previous
    assert reads.pivot(["badge", "shift"], "visit", "score")[0]["before"] == 7


def test_names_and_source_protection(tmp_path):
    path = tmp_path / "source.ep"
    ScenarioList([Scenario({"id": "x", "variable": "id", "value": 2})]).git.save(
        path, sync_coop=False
    )
    original = path.read_bytes()
    assert (
        invoke("pivot", path, "--id", "id", "--check-only", code=5)["status"] == "error"
    )
    assert invoke("pivot", path, "-o", path, code=2)["status"] == "error"
    assert (
        invoke("unpivot", path, "--value", "absent", "-o", "-", code=5)["status"]
        == "error"
    )
    assert (
        invoke("unpivot", path, "--id", "value", "--value", "id", "-o", "-", code=5)[
            "status"
        ]
        == "error"
    )
    assert original == path.read_bytes()


def test_typed_groups_and_identical_duplicates(tmp_path):
    path = tmp_path / "mixed.ep"
    rows = ScenarioList(
        [
            Scenario({"id": value, "variable": "score", "value": 2})
            for value in (1, True, "1")
        ]
    )
    rows.git.save(path, sync_coop=False)
    assert (
        invoke("pivot", path, "--id", "id", "--check-only")["data"]["scenario_count"]
        == 3
    )
    rows.append(Scenario(dict(rows[0])))
    rows.git.save(path, sync_coop=False)
    (detail,) = invoke("pivot", path, "--id", "id", "--check-only", code=5)["error"][
        "details"
    ]
    assert detail["rows"] == [1, 4] and detail["values"] == [2, 2]


def test_direct_workbook_preserves_headers_ids_and_nulls(tmp_path):
    import pytest

    book = pytest.importorskip("openpyxl").Workbook()
    pytest.importorskip("pandas")
    path = tmp_path / "measurements.xlsx"
    sheet = book.create_sheet("Counts")
    sheet.append(["site code", "visit one", "visit two"])
    sheet.append(["007", None, 0])
    sheet.append(["NA", 14, 2])
    book.save(path)
    args = [
        "unpivot",
        path,
        "--id",
        "site code",
        "--value",
        "visit one",
        "--value",
        "visit two",
        "-o",
        "-",
    ]
    assert "Counts" in invoke(*args, code=5)["error"]["message"]
    result = ScenarioList.from_dict(invoke(*args, "--sheet", "counts"))
    assert [dict(row) for row in result] == [
        {"site code": "007", "variable": "visit one", "value": None},
        {"site code": "007", "variable": "visit two", "value": 0},
        {"site code": "NA", "variable": "visit one", "value": 14},
        {"site code": "NA", "variable": "visit two", "value": 2},
    ]


@pytest.mark.parametrize("command", ["pivot", "unpivot"])
def test_suffixless_output_cannot_replace_source(tmp_path, command):
    path = tmp_path / "counts.ep"
    ScenarioList([Scenario({"variable": "score", "value": 2})]).git.save(path, sync_coop=False)
    original = path.read_bytes()
    args = ["--value", "value"] if command == "unpivot" else []
    assert invoke(command, path, *args, "-o", path.with_suffix(""), code=2)["status"] == "error"
    assert path.read_bytes() == original


@pytest.mark.parametrize("reserved", ["edsl_version", "edsl_class_name"])
@pytest.mark.parametrize("option", ["--name-column", "--value-column", "pivot"])
def test_reserved_output_columns_rejected_before_save(tmp_path, reserved, option):
    path, target = tmp_path / "source.ep", tmp_path / "out.ep"
    ScenarioList([Scenario({"variable": reserved, "value": 42})]).git.save(path, sync_coop=False)
    args = ["pivot", path] if option == "pivot" else ["unpivot", path, "--value", "value", option, reserved]
    result = invoke(*args, "-o", target, code=5)
    assert "reserved" in result["error"]["message"].lower()
    assert not target.exists()
