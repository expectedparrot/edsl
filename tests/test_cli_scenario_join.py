import json

from click.testing import CliRunner

from edsl import Scenario, ScenarioList
from edsl.__main__ import app


def save_list(path, rows, codebook=None):
    obj = ScenarioList([Scenario(row) for row in rows], codebook=codebook)
    path.write_text(json.dumps(obj.to_dict()))


def test_join_keeps_repeats_and_reports_incomplete_coverage(tmp_path):
    left, right, dest = [
        tmp_path / name for name in ("visits.json", "lookup.json", "joined.ep")
    ]
    visits = [
        {"visit": i, "site": "A", "wave": wave}
        for i, wave in enumerate(("spring", "fall", "summer", "summer", "spring"), 1)
    ]
    save_list(left, visits, {"visit": "Visit ID"})
    rates = [
        {"site": "A", "wave": "spring", "rate": 0},
        {"site": "A", "wave": "fall", "rate": 9},
    ]
    save_list(right, rates, {"rate": "Fee"})
    cmd = [
        "scenarios",
        "join",
        str(left),
        str(right),
        "--on",
        "site",
        "--on",
        "wave",
        "--id-field",
        "visit",
        "--max-examples",
        "1",
        "-o",
        str(dest),
    ]
    runner = CliRunner()
    result = runner.invoke(app, cmd)
    assert result.exit_code == 0, result.output
    receipt = json.loads(result.stdout)["data"]
    assert (
        receipt["input_rows"],
        receipt["matched_rows"],
        receipt["unmatched_rows"],
    ) == (5, 3, 2)
    assert receipt["examples_truncated"] is True
    assert receipt["unmatched_examples"] == [
        {"input_row": 3, "key": {"site": "A", "wave": "summer"}, "id": 3}
    ]
    out = ScenarioList.git.load(dest, sync_coop=False)
    assert out.codebook == {"rate": "Fee", "visit": "Visit ID"}
    assert [dict(row) for row in out] == [
        dict(row, rate=price) for row, price in zip(visits, [0, 9, None, None, 0])
    ]
    before = dest.read_bytes()

    result = runner.invoke(app, cmd + ["--require-match"])
    assert result.exit_code == 5
    assert json.loads(result.stdout)["error"]["details"][0]["unmatched_rows"] == 2
    for fields, expected in (
        (rates + [rates[0]], "same join key"),
        ([dict(rates[0], visit="shadow")], "Overlapping"),
        ([dict(rates[0], wave=None)], "null join key"),
        ([{"site": "A"}], "missing join fields"),
    ):
        save_list(right, fields)
        result = runner.invoke(app, cmd)
        assert result.exit_code == 5, result.output
        failure = json.loads(result.stdout)["error"]
        assert expected in failure["message"]
        if expected == "same join key":
            assert failure["details"][0]["lookup_rows"] == [1, 3]
        assert dest.read_bytes() == before

    save_list(right, [rates[0], dict(rates[0], rate=99)])
    audit = cmd[:-2] + ["--check-only"]
    invalid = runner.invoke(app, audit)
    assert invalid.exit_code == 5, invalid.output
    details = json.loads(invalid.stdout)["error"]["details"][0]
    assert details["sample_value_differences"] == {"rate": [0, 99]}
    assert details["affected_input_rows"] == 2
    assert details["affected_examples"] == [{"input_row": 1, "id": 1}]
    assert details["examples_truncated"]
    save_list(right, rates)
    result = runner.invoke(app, audit)
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["data"]["unmatched_rows"] == 2
    assert "saved" not in json.loads(result.stdout)["data"]
    assert runner.invoke(app, cmd + ["--check-only"]).exit_code == 2
    assert runner.invoke(app, cmd[:-2]).exit_code == 2
    assert dest.read_bytes() == before
