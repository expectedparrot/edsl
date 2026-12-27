"""Data binding, independent checks and replay of empirical simulations."""

from dataclasses import replace
import json
import os

import pytest

from edsl.dataset import Dataset
from edsl.examples.shared_state.moment_estimation import service_times
from edsl.sharedstate import (
    CalibrationPlan,
    CalibrationResults,
    CrossValidation,
    CrossValidationResults,
    Command,
    Each,
    Equilibrium,
    FixedPoint,
    Machine,
    Member,
    ObservedMoment,
    Param,
    Population,
    Simulation,
    StateType as T,
    Views,
    arg,
    assign,
    field,
    state_field,
)
from edsl.sharedstate.simulation.calibration import _records, _split

rust = pytest.mark.skipif(os.getenv("EDSL_TEST_RUST") != "1", reason="requires Rust")


def plan():
    unit = Machine(
        "Unit",
        {},
        {"value": state_field(T.number(), 0.0)},
        {
            "step": Command(
                {"x": T.number(), "scale": T.number()},
                (assign("value", arg("scale") * arg("x")),),
            )
        },
        {"value": field("value"), "square": field("value") * field("value")},
    )
    return Simulation(
        {"units": Population(unit, members=[{"x": 0.0}])},
        [Each("units", "step", dict(x=Member("x"), scale=Param("scale")))],
        max_rounds=1,
        parameters={"scale": 1.0},
        record={k: Views("units", k) for k in unit.view},
    )


def examples():
    return [
        dict(
            id=f"unit-{i}",
            size=float(i),
            y=2.0 * i,
            z=4.0 * i * i + 1.0,
            kind="small" if i < 4 else "large",
        )
        for i in range(1, 7)
    ]


def settings():
    return dict(
        parameters={"scale": (0.0, 5.0)},
        population="units",
        inputs={"x": "size"},
        key="id",
        moments={"value": "y"},
        checks={"square": "z"},
        group_by="kind",
    )


def test_inputs(tmp_path):
    rows = examples()
    one, two = _split(rows, 0.333, "id", 7)
    a, b = _split(rows[::-1], 0.333, "id", 7)
    assert a == one[::-1] and b == two[::-1] and len(two) == 2
    ds = Dataset([{"answer.x": [2.0, 3.0]}, {"name": ["a", "b"]}])
    assert _records(ds) == [
        {"answer.x": 2.0, "name": "a"},
        {"answer.x": 3.0, "name": "b"},
    ]
    p = tmp_path / "data.csv"
    p.write_text("a,a\n1,2\n")
    with pytest.raises(ValueError, match="CSV"):
        _records(p)
    for overrides, match in [
        (dict(holdout=rows), "unique"),
        (dict(holdout=0.99), "both"),
        (dict(holdout=-0.5), "fraction"),
        (dict(inputs={"x": "y"}), "Outcome"),
        (dict(checks={"other": "z"}), "recorded"),
        (dict(checks={"value": "z"}), "Duplicate"),
        (dict(population="other"), "population"),
        (dict(moments=[ObservedMoment("value", "y", "variance")]), "individual"),
        (dict(moments={"value": "absent"}), "numeric"),
    ]:
        with pytest.raises(ValueError, match=match):
            plan().fit(rows, **{**settings(), **overrides})
    with pytest.raises(ValueError, match="numeric"):
        plan().fit([dict(rows[0], y=float("inf"))], **settings())


@rust
def test_independent_targets_and_group_scores(tmp_path):
    rows = examples()
    holdout = [dict(rows[-1], y=11.0, kind="<script>bad()</script>")]
    result = plan().fit(rows[:-1], holdout=holdout, **settings())
    assert result.estimation.rows["converged"]
    assert result.estimates["scale"] == pytest.approx(2.0)
    assert result.rows["counts"] == {"training": 5, "holdout": 1}
    assert result.fitted().machines["units"].members == [
        {"x": float(i)} for i in range(1, 6)
    ]
    assert result.fitted(holdout).size("units") == 1
    assert result.rows["sensitivity"][0]["derivative"] == pytest.approx(3.0)
    assert result.rows["sensitivity"][0]["change"] == pytest.approx(0.15)
    assert len(result.residuals) == 12 and len(result.summary) == 10
    summary = {(r["split"], r["group"], r["output"]): r for r in result.rows["summary"]}
    assert summary["training", "small", "square"]["gap"] == pytest.approx(-1.0)
    assert not summary["training", "small", "square"]["used"]
    row = summary["holdout", None, "value"]
    assert row["gap"] == pytest.approx(1.0)
    assert row["rmse"] == pytest.approx(1.0) and row["baseline_rmse"] == pytest.approx(
        5.0
    )
    replay = CalibrationResults.from_json(result.to_json())
    assert json.loads(replay.to_json()) == json.loads(result.to_json())
    html = replay.report(tmp_path / "report.html", title="<test>").read_text()
    assert (
        "&lt;test&gt;" in html and "<script>bad()" not in html and "unit-1" not in html
    )
    changed = plan().fit(
        [dict(row, z=0.0) for row in rows[:-1]],
        holdout=[dict(holdout[0], y=-5.0)],
        **settings(),
    )
    assert changed.estimation.rows == result.estimation.rows


@rust
def test_aggregate_csv(tmp_path):
    p = tmp_path / "service.csv"
    p.write_text("duration\n2\n3.5\n3.5\n3.5\n3.5\n5\n")
    study = service_times()
    fit = study.simulation.fit(
        p,
        parameters=study.bounds,
        moments=[
            ObservedMoment("time", "duration"),
            ObservedMoment("square", "duration", "second_moment"),
        ],
        holdout=[{"duration": 4.0}],
    )
    assert fit.estimates == pytest.approx(dict(setup=2.0, width=3.0), abs=0.08)
    assert fit.rows["summary"][1]["observed"] == 13.0
    assert fit.rows["summary"][2]["gap"] == pytest.approx(-0.5)
    assert fit.rows["summary"][2]["rmse"] is None
    assert not fit.rows["residuals"]
    assert fit.report(tmp_path / "aggregate.html").is_file()


@rust
def test_nested_predictions():
    from edsl.examples.shared_state.equilibrium import inventory

    model = replace(
        inventory(),
        strategies=(),
        updates=(FixedPoint("forecast", "demand", rate=0.8),),
    )
    fit = model.fit(
        [{"demand": 6.0}], parameters={"potential": (5.0, 11.0)}, moments=["demand"]
    )
    assert isinstance(fit.fitted(), Equilibrium)
    assert fit.estimates["potential"] == pytest.approx(7.0, abs=0.0001)
    assert fit.rows["summary"][0]["predicted"] == pytest.approx(6.0)


def test_choice_scores():
    sample = CalibrationResults(
        None,
        dict(
            residuals=[
                dict(output="a", split="holdout", id="1", observed=1.0, predicted=0.75),
                dict(output="b", split="holdout", id="1", observed=0.0, predicted=0.25),
            ],
            summary=[
                dict(
                    output=k,
                    split="holdout",
                    group=None,
                    n=1,
                    rmse=0.25,
                    baseline_rmse=0.5,
                )
                for k in ("a", "b")
            ],
        ),
    )
    assert sample.choice_scores(["a", "b"])[0]["improvement"] == 0.75
    sample.rows["residuals"][0]["predicted"] = 0.9
    with pytest.raises(ValueError, match="summing"):
        sample.choice_scores(["a", "b"])


def paired_design():
    options = settings()
    key = options.pop("key")
    group = options.pop("group_by")
    candidate = CalibrationPlan(plan(), **options)
    return CrossValidation(
        {"linear": candidate},
        key=key,
        block_by=group,
        group_by=group,
        folds=2,
        score="square",
    )


def test_shared_folds_and_portable_bindings():
    cv = paired_design()
    p = cv.candidates["linear"]
    assert json.loads(CalibrationPlan.from_json(p.to_json()).to_json()) == json.loads(
        p.to_json()
    )
    clone = CrossValidation.from_json(cv.to_json())
    rows = examples()
    assignments = cv.split(rows)
    assert assignments == clone.split(rows[::-1])[::-1]
    assert len({(r["fold"], r["block"]) for r in assignments}) == 2
    assert {a["id"] for a in assignments} == {r["id"] for r in rows}
    with pytest.raises(ValueError, match="blocks"):
        replace(cv, folds=3).split(rows)
    with pytest.raises(ValueError, match="unique"):
        cv.split(rows + rows[:1])
    with pytest.raises(ValueError, match="same observations"):
        replace(cv, candidates={"a": p, "b": replace(p, checks={"square": "other"})})
    with pytest.raises(ValueError, match="missing scored"):
        replace(cv, score="unknown")
    with pytest.raises(ValueError, match="either"):
        replace(cv, choices=("value", "square"))
    with pytest.raises(ValueError, match="distinct"):
        replace(cv, score=None, choices=("value", "value"))


def test_failed_fold_stops_comparison(monkeypatch):
    def failed(*args, **kwargs):
        raise RuntimeError("failed to converge")

    monkeypatch.setattr(CalibrationPlan, "fit", failed)
    with pytest.raises(RuntimeError, match="linear.*fold 0.*failed to converge"):
        paired_design().run(examples())


@rust
def test_held_out_labels_cannot_change_fit(tmp_path):
    cv = CrossValidation.from_json(paired_design().to_json())
    rows = examples()
    result = cv.run(rows)
    overall, *groups = result.rows["scores"]
    assert overall["model"] == pytest.approx(1.0, abs=1e-5)
    assert {r["group"]: r["n"] for r in groups} == {"small": 3, "large": 3}
    assert {r["folds"] for r in groups} == {1}
    assert len(result.rows["predictions"]) == 12
    assert all(r["split"] == "holdout" for r in result.rows["predictions"])
    original = next(
        r for r in result.rows["folds"] if r["fold"] == 0 and r["group"] is None
    )
    for row, assigned in zip(rows, cv.split(rows), strict=True):
        if assigned["fold"] == 0:
            row["y"] *= 1.5
            row["z"] += 10
    changed = cv.run(rows)
    updated = next(
        r for r in changed.rows["folds"] if r["fold"] == 0 and r["group"] is None
    )
    assert updated["estimates"] == original["estimates"]
    assert updated["model"] == pytest.approx(11.0, abs=1e-5)
    restored = CrossValidationResults.from_json(result.to_json())
    assert restored.rows == result.rows
    for table in (
        restored.assignments,
        restored.predictions,
        restored.folds,
        restored.scores,
    ):
        assert isinstance(table, Dataset)
    html = restored.report(tmp_path / "cv.html", title="<script>").read_text()
    assert "unit-1" not in html and "&lt;script&gt;" in html and "<script>" not in html


@rust
def test_aggregate_candidates_pool_squared_errors_by_fold_size():
    from edsl.examples.shared_state.model_comparison import (
        service_comparison,
        service_records,
    )

    cv = CrossValidation.from_json(service_comparison().to_json())
    rows = service_records()
    result = cv.run(rows)
    assert len(result.rows["scores"]) == 2
    late = [r for r in result.rows["predictions"] if r["output"] == "late"]
    assert len(late) == 6 and all(not r["used"] for r in late)
    for score in result.rows["scores"]:
        fold_rows = [r for r in late if r["candidate"] == score["candidate"]]
        assert sorted(r["n"] for r in fold_rows) == [18, 21, 21]
        assert score["n"] == 60
        assert score["model"] ** 2 == pytest.approx(
            sum(r["n"] * r["gap"] ** 2 for r in fold_rows) / 60
        )
    assert result.rows["scores"][0]["baseline"] == result.rows["scores"][1]["baseline"]


@rust
def test_choice_score_uses_out_of_fold_probabilities_and_training_shares():
    base = plan()
    unit = base.machines["units"]
    machine = replace(
        unit.machine, view={"yes": field("value"), "no": field("value") * -1.0 + 1.0}
    )
    sim = replace(
        base,
        machines={"units": replace(unit, machine=machine)},
        record={k: Views("units", k) for k in machine.view},
    )
    p = CalibrationPlan(
        sim,
        parameters={"scale": (0.0, 1.0)},
        population="units",
        inputs={"x": "x"},
        moments={"yes": "y"},
        checks={"no": "other"},
    )
    cv = CrossValidation({"constant": p}, key="id", folds=2, choices=("yes", "no"))
    data = [dict(id=i, x=1.0, y=0, other=1) for i in range(7)]
    for row, a in zip(data, cv.split(data), strict=True):
        row.update(y=a["fold"], other=1 - a["fold"])
    # Each fold contains just one class. Training shares predict the other
    # class with certainty, so both squared probability errors are one.
    result = cv.run(data)
    (score,) = result.rows["scores"]
    assert score["baseline"] == pytest.approx(2.0)
    assert score["model"] == pytest.approx(2.0, abs=1e-5)
    assert score["n"] == 7
