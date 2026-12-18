import json

from click.testing import CliRunner

from edsl import Scenario, ScenarioList
from edsl.__main__ import app


def save_list(path, rows, codebook=None):
    obj = ScenarioList([Scenario(row) for row in rows], codebook=codebook)
    path.write_text(json.dumps(obj.to_dict()))


def test_join_csv_inputs_by_text_key(tmp_path):
    people, lookup, dest = (tmp_path / n for n in ("people.csv", "lookup.csv", "joined.ep"))
    people.write_text("id,name\n007,Ari\n7,Bo\n")
    lookup.write_text('id,note\n7,Second\n007,"First, today"\n')
    cmd = ["scenarios", "join", str(people), str(lookup), "--on", "id", "--require-match"]
    runner = CliRunner()
    check = runner.invoke(app, cmd + ["--check-only"])
    assert check.exit_code == 0, check.output
    assert json.loads(check.output)["data"]["matched_rows"] == 2
    result = runner.invoke(app, cmd + ["-o", str(dest)])
    assert result.exit_code == 0, result.output
    expected = [{"id": "007", "name": "Ari", "note": "First, today"},
                {"id": "7", "name": "Bo", "note": "Second"}]
    assert [dict(row) for row in ScenarioList.git.load(dest, sync_coop=False)] == expected

    for source in (people, lookup):
        before = source.read_bytes()
        assert runner.invoke(app, cmd + ["-o", str(source)]).exit_code == 2
        assert source.read_bytes() == before
    before = dest.read_bytes()
    lookup.write_text("id,note\n7\n")
    invalid = runner.invoke(app, cmd + ["-o", str(dest)])
    assert invalid.exit_code == 5 and json.loads(invalid.output)["error"]["code"] == "INVALID_CSV"
    assert dest.read_bytes() == before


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


def test_required_lookup_values_distinguish_matches_and_populated_fields(tmp_path):
    runner = CliRunner()
    left, right, dest = [tmp_path / name for name in ("visits.json", "rates.json", "release.ep")]
    codes = ["A", "B", "C", "D", "B", "E"]
    save_list(left, [{"site": site, "visit": f"{i:03}"} for i, site in enumerate(codes, 1)])
    rates = [
        {"site": "A", "fee": 0, "active": False, "note": None},
        {"site": "B", "fee": float("nan"), "active": True},
        {"site": "C", "active": True},
        {"site": "D", "fee": "  ", "active": True},
        {"site": "unused", "fee": None},
    ]
    # Scenario.to_dict normalizes NaN. Exercise a source file written by json.dump directly.
    right.write_text(json.dumps({"scenarios": rates, "edsl_class_name": "ScenarioList"}))
    cmd = ["scenarios", "join", str(left), str(right), "--on", "site", "--id-field", "visit"]
    check = ["--require-value", "fee", "--require-value", "active"]
    ordinary = runner.invoke(app, cmd + ["--check-only"])
    assert ordinary.exit_code == 0, ordinary.output
    values = json.loads(ordinary.stdout)["data"]["lookup_values"]
    assert values["missing_by_field"] == {"fee": 4, "note": 5}
    dest.write_bytes(b"previous release")
    result = runner.invoke(app, cmd + check + ["--output", str(dest)])
    assert result.exit_code == 5, result.output
    coverage = json.loads(result.stdout)["error"]["details"][0]
    assert coverage["unmatched_rows"] == 1
    assert coverage["unmatched_examples"][0]["id"] == "006"
    values = coverage["lookup_values"]
    assert values["incomplete_matched_rows"] == 4 and values["missing_by_field"] == {"fee": 4}
    assert [(row["id"], row["missing_values"]) for row in values["examples"]] == [
        ("002", {"fee": "null"}), ("003", {"fee": "absent"}), ("004", {"fee": "blank"}), ("005", {"fee": "null"})
    ]
    bounded = runner.invoke(app, cmd + check + ["--max-examples", "0", "--check-only"])
    values = json.loads(bounded.stdout)["error"]["details"][0]["lookup_values"]
    assert values["examples_truncated"] and values["examples"] == [] and values["incomplete_matched_rows"] == 4
    unknown = runner.invoke(app, cmd + ["--require-value", "price", "--output", str(dest)])
    assert unknown.exit_code == 5 and "fee" in json.loads(unknown.stdout)["error"]["suggestion"]
    assert dest.read_bytes() == b"previous release"
    save_list(right, [{"site": site, "fee": 0, "active": False, "note": None} for site in sorted(set(codes))])
    dest = tmp_path / "verified.ep"
    good = runner.invoke(app, cmd + check + ["--output", str(dest)])
    assert good.exit_code == 0, good.output
    receipt = json.loads(good.stdout)["data"]["lookup_values"]
    assert receipt["checked_fields"] == ["active", "fee"] and receipt["incomplete_matched_rows"] == 0
    saved = ScenarioList.git.load(dest, sync_coop=False)
    assert [r["site"] for r in saved] == codes
    assert all(r["fee"] == 0 and r["active"] is False for r in saved)
