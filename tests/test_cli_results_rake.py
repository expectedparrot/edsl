import csv
import json

import pytest
from click.testing import CliRunner

from edsl.__main__ import app


def invoke(tmp_path, sample, targets, *extra):
    respondents = tmp_path / "respondents.csv"
    population = tmp_path / "targets.csv"
    respondents.write_text(sample)
    population.write_text("variable,category,target_share\n" + targets)
    return CliRunner().invoke(app, ["results", "rake", str(respondents), "--targets", str(population),
                                    "--id-field", "id", *extra])


def test_infeasible_cap_reports_cost_of_trimming(tmp_path):
    sample = "id,group\n" + "".join(f"{i:03d},{'rural' if i < 3 else 'urban'}\n" for i in range(30))
    targets = "group,rural,.3\ngroup,urban,.7\n"
    dest = tmp_path / "weights.csv"
    result = invoke(tmp_path, sample, targets, "--cap", "2", "-o", str(dest))
    assert result.exit_code == 0, result.output
    envelope = json.loads(result.stdout)
    data = envelope["data"]
    assert envelope["warnings"]
    assert data["bounded_method"] == "trim_and_redistribute"
    assert data["cap_conflicts"] == [{"variable": "group", "category": "rural",
                                      "target_share": .3, "max_possible_share": .2}]
    assert data["unbounded"]["max_to_mean"] == pytest.approx(3)
    assert data["bounded"]["max_to_mean"] == pytest.approx(2)
    assert data["bounded"]["max_margin_error_pp"] == pytest.approx(10)
    assert data["margins"][0]["unweighted_share"] == pytest.approx(.1)
    assert data["bounded"]["effective_n"] == pytest.approx(30**2 / (3 * 2**2 + 27 * (24/27)**2))
    with dest.open() as stream:
        rows = list(csv.DictReader(stream))
    assert [row["id"] for row in rows] == [f"{i:03d}" for i in range(30)]
    for col in ("bounded_weight", "unbounded_weight"):
        assert sum(float(row[col]) for row in rows) == pytest.approx(30)

    looser = invoke(tmp_path, sample, targets, "--cap", "4")
    assert looser.exit_code == 0
    fitted = json.loads(looser.stdout)
    assert fitted["data"]["bounded_method"] == "bounded_raking"
    assert fitted["data"]["bounded"]["max_margin_error_pp"] < 1e-6
    assert not fitted["warnings"]


def test_feasible_cap_restores_two_overlapping_margins(tmp_path):
    sample = "id,zone,mode,base\n01,N,X,40\n02,N,X,1\n03,N,Y,1\n04,S,X,1\n05,S,Y,1\n06,S,Y,1\n"
    targets = "zone,N,.5\nzone,S,.5\nmode,X,.5\nmode,Y,.5\n"
    result = invoke(tmp_path, sample, targets, "--base-weight", "base", "--cap", "1.3")
    assert result.exit_code == 0, result.stdout
    data = json.loads(result.stdout)["data"]
    assert data["unbounded"]["max_to_mean"] > 1.3
    assert data["bounded"]["max_to_mean"] <= 1.300001
    assert data["bounded"]["max_margin_error_pp"] <= 1e-6
    assert data["bounded"]["effective_n"] > data["unbounded"]["effective_n"]
    assert data["margins"][0]["base_weighted_share"] == pytest.approx(42/45)


@pytest.mark.parametrize("sample,targets", [
    ("id,group\n01,A\n01,B\n", "group,A,1\n"),
    ("id,group\n01,A\n02,\n", "group,A,1\n"),
    ("id,group\n01,A\n", "group,A,.4\ngroup,B,.6\n"),
    ("id,group\n01,A\n", "group,A,.5\n"),
])
def test_rejects_invalid_inputs_without_overwriting_output(tmp_path, sample, targets):
    dest = tmp_path / "weights.csv"
    dest.write_text("previous weights")
    result = invoke(tmp_path, sample, targets, "--cap", "2", "-o", str(dest))
    assert result.exit_code == 5
    assert json.loads(result.stdout)["error"]["code"] == "VALIDATION_ERROR"
    assert dest.read_text() == "previous weights"
