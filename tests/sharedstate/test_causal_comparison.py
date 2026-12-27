"""Finite treatment changes within trials, including contrasting mechanisms."""

import json
import math
import os
import pytest
from edsl.sharedstate import CausalComparison, Hypothesis, SimulationResults
from edsl.examples.shared_state.paired_opinions import deliberation, study


def design():
    return Hypothesis(
        "More input raises output.",
        vary={"intensity": [0, 2, 3], "season": [0, 1]},
        measure=["output", "later"],
    ).scm(
        {
            "output": {"intensity": "positive"},
            "later": {"output": "positive", "intensity": "negative"},
        }
    )


def runs(multiplier=1):
    # The large seed and season offsets should vanish under paired subtraction.
    rows = []
    for seed, effect in [(10, -2), (45, 0), (90, 5)]:
        for intensity in (0, 2, 3):
            for season in (0, 1):
                output = 1000 * seed + 100 * season + multiplier * effect * intensity
                rows.append(
                    {
                        "param.intensity": intensity,
                        "param.season": season,
                        "seed": seed,
                        "rejections": 0,
                        "output": output,
                        "later": -output,
                        "unrelated": "private answer",
                    }
                )
    return SimulationResults({"runs": rows, "decisions": [{"text": "secret prompt"}]})


def test_seed_matching_strata_uncertainty_and_directions(tmp_path):
    alt = runs(2)
    alt.rows["runs"].reverse()
    comp = design().compare({"A": runs(), "B": alt}, treatment="intensity")
    summary = comp.summary.to_dicts()
    assert len(summary) == 2 * 2 * 2 * 2
    assert comp.seeds == (10, 45, 90)
    assert {r["fixed"]["season"] for r in summary} == {0, 1}
    assert summary[0]["difference"] is None
    assert summary[1]["change"] == 4
    assert summary[1]["difference"] == 2
    # Sample variance of (-4,0,10) is 52, for both A and B minus A.
    assert summary[0]["standard_error"] == pytest.approx(math.sqrt(52 / 3))
    assert summary[1]["difference_se"] == summary[0]["standard_error"]
    assert summary[0]["expected"] == "higher"
    assert summary[0]["opposite_seed"] == 10 and summary[0]["opposite"] == 1
    assert summary[2]["expected"] is None  # mediating path
    assert summary[2]["opposite"] is None
    assert all((r["lower"], r["unchanged"], r["higher"]) == (1, 1, 1) for r in summary)
    pairs = comp.pairs.to_dicts()
    assert len(pairs) == 3 * len(summary)
    assert pairs[3]["change"] == -8 and pairs[3]["difference"] == -4
    assert pairs[3]["seed"] == 10 and pairs[3]["model"] == "B"
    assert CausalComparison.from_json(comp.to_json()) == comp
    report = comp.report(tmp_path / "comparison.html").read_text()
    for text in [report, comp.to_json()]:
        assert "secret prompt" not in text and "private answer" not in text


def test_single_pair_and_tolerance():
    h = Hypothesis(
        "Time falls.", {"mode": ["b", "a"]}, ["time"], scores={"mode": {"a": 1, "b": 5}}
    )
    scm = h.scm({"time": {"mode": "negative"}})
    result = SimulationResults(
        {
            "runs": [
                {"param.mode": "b", "time": 2.0, "seed": 5, "rejections": 0},
                {"param.mode": "a", "time": 2.01, "seed": 5, "rejections": 0},
            ]
        }
    )
    row = next(
        scm.compare({"only": result}, treatment="mode", tolerance=0.02).summaries()
    )
    assert row["expected"] == "higher" and row["unchanged"] == 1
    assert row["standard_error"] is None
    assert row["change"] == pytest.approx(0.01)
    rev = next(
        scm.compare({"only": result}, treatment="mode", baseline="a").summaries()
    )
    assert rev["expected"] == "lower" and rev["lower"] == 1


def test_bad_runs_cannot_be_silently_dropped():
    scm = design()
    for options in (
        {"treatment": "oops"},
        {"treatment": "season", "baseline": 10},
        {"treatment": "season", "tolerance": -1},
        {"treatment": "season", "tolerance": math.nan},
    ):
        with pytest.raises(ValueError):
            scm.compare({"A": runs()}, **options)
    for update in (
        {"rejections": 1},
        {"output": None},
        {"output": math.inf},
        {"seed": False},
        {"seed": 45},
    ):
        data = runs()
        data.rows["runs"][0].update(update)
        with pytest.raises(ValueError):
            scm.compare({"A": data}, treatment="season")
    data = runs()
    data.rows["runs"].pop()
    with pytest.raises(ValueError, match="complete"):
        scm.compare({"A": data}, treatment="season")
    data = runs()
    for r in data.rows["runs"]:
        r["seed"] += 1
    with pytest.raises(ValueError, match="same trial seeds"):
        scm.compare({"A": runs(), "B": data}, treatment="season")


def test_html_safe_labels_and_serialization_checks():
    name = "</script><script>alert(1)</script>"
    comp = design().compare({name: runs()}, treatment="season")
    assert name not in comp.html()
    value = comp.to_dict()
    value["models"][0]["cells"][1]["outcomes"]["later"].pop()
    with pytest.raises(ValueError, match="one observation"):
        CausalComparison.from_dict(value)


@pytest.mark.parametrize("mode", ["simultaneous", "random"])
def test_consensus_measures(mode):
    plan = study().bind(deliberation(mode)).replicate(3)
    result = plan.run()
    for row in result.rows["runs"]:
        assert row["rounds"] == row["round"] and row["spread"] < 0.001
        assert row["drift"] == abs(row["mean"] - 0.5)
        if mode == "simultaneous":
            assert row["drift"] < 1e-12
    if os.getenv("EDSL_TEST_RUST") == "1":
        native = plan.run(backend="rust", optimize=True)
        assert native.rows == result.rows


def test_history_uses_seed_and_round_not_position():
    plan = study().bind(deliberation("random")).replicate(2)
    result = plan.run()
    result.rows["rounds"].reverse()
    result.rows["runs"].reverse()

    def compare():
        return study().scm.compare({"one": result}, treatment="weight", history=True)

    comp = compare()
    assert comp.history["one"][(1.0,)]["mean"][0][0] == 0.5
    assert (
        comp.history["one"][(1.0,)]["mean"][0][-1]
        == comp.models["one"][(1.0,)]["mean"][0]
    )
    # Additional person-level opinions in the source are excluded.
    data = comp.to_dict()
    assert "opinions" not in json.dumps(data)
    assert CausalComparison.from_json(comp.to_json()) == comp
    result.rows["rounds"][0]["drift"] += 1
    with pytest.raises(ValueError, match="Final outcomes"):
        compare()
    result.rows["rounds"][0]["drift"] = result.rows["runs"][0]["drift"]
    result.rows["rounds"].pop()
    with pytest.raises(ValueError, match="complete history"):
        compare()


def test_patterns_pair_multiple_outcomes_within_each_seed_and_condition():
    a, b = runs(), runs()
    for row in b.rows["runs"]:
        row["later"] = row["output"]
    b.rows["runs"].reverse()
    c = design().compare({"A": a, "B": b}, treatment="intensity", tolerance=4)
    rows = c.patterns.to_dicts()
    group = [r for r in rows if r["level"] == 2 and r["fixed"] == {"season": 1}]
    assert len(group) == 4
    assert group[0]["directions"] == {"output": "unchanged", "later": "unchanged"}
    assert group[0]["count"] == 2 and group[0]["share"] == 2 / 3
    assert group[1]["directions"] == {"output": "higher", "later": "lower"}
    assert group[1]["example_seed"] == 90
    assert group[3]["directions"] == {"output": "higher", "later": "higher"}
    assert sum(r["count"] for r in rows) == 3 * 2 * 2 * 2
