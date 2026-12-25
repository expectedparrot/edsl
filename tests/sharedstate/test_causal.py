"""Native causal plans, with no model credentials or AISS dependency."""

from dataclasses import replace
import os

import pytest

from edsl import Model
from edsl.examples.shared_state.auction_scm import auction, hypothesis, strategies
from edsl.sharedstate import FittedSCM, Hypothesis, SCM, SimulationResults


def test_mediation_and_intervention():
    h = Hypothesis(
        "Training increases skill, which increases wages.",
        vary={"hours": [0, 1, 2]},
        measure=["skill", "wage"],
    )
    assert Hypothesis.from_json(h.to_json()) == h
    scm = h.scm(
        {
            "wage": {"hours": "negative", "skill": "positive"},
            "skill": {"hours": "positive"},
        }
    )
    assert '"skill" -> "wage"' in scm.to_dot()
    assert SCM.from_json(scm.to_json()) == scm
    rows = [
        dict(hours=x, skill=m, wage=2 + x + 3 * m)
        for x in range(3)
        for m in (2 * x - 1, 2 * x + 1)
    ]
    fit = scm.fit(rows)
    assert FittedSCM.from_json(fit.to_json()).predict(hours=1) == pytest.approx(
        {"skill": 2, "wage": 9}
    )
    assert fit.predict(hours=1, skill=0)["wage"] == pytest.approx(3)
    # A hypothesis can be contradicted. Signs must never constrain the fit.
    direct = next(
        r
        for r in fit.effects.to_dicts()
        if r["cause"] == "hours" and r["outcome"] == "wage"
    )
    assert direct["expected"] == "negative"
    assert direct["estimate"] == pytest.approx(1)
    with pytest.raises(ValueError, match="earlier"):
        h.scm({"skill": {"wage": "positive"}, "wage": {"skill": "positive"}})
    with pytest.raises(ValueError, match="declared"):
        fit.predict(hours=1, fake=2)


def test_ordinal_treatment_and_hc3():
    h = Hypothesis(
        "Passing the bar helps.",
        vary={"exam": ["pass", "fail"]},
        measure=["hired"],
        scores={"exam": {"fail": 0, "pass": 1}},
    )
    rows = [
        dict(exam=x, hired=y)
        for x, ys in (("pass", [1, 1, 0]), ("fail", [0, 1, 0]))
        for y in ys
    ]
    fit = h.scm().fit(SimulationResults({"runs": rows}).runs)
    assert fit.predict(exam="pass")["hired"] == pytest.approx(2 / 3)
    assert fit.equations["hired"]["standard_errors"]["exam"] == pytest.approx(
        (1 / 3) ** 0.5
    )
    with pytest.raises(ValueError, match="Unknown"):
        fit.predict(exam="maybe")
    with pytest.raises(ValueError, match="finite"):
        h.scm().fit([*rows, dict(exam="pass", hired=float("nan"))])
    with pytest.raises(ValueError, match="Rank"):
        h.scm().fit(rows[:3])
    with pytest.raises(ValueError, match="leverage"):
        h.scm().fit(rows[:4])
    with pytest.raises(ValueError, match="Missing"):
        h.scm().fit([{}])


def test_replicated_experiment_cluster_and_coverage():
    scm = Hypothesis(
        "More input raises output.", vary={"x": [0, 1]}, measure=["y"]
    ).scm()
    rows = [
        {"param.x": x, "seed": s, "rejections": 0, "y": x * s}
        for x in (0, 1)
        for s in (1, 2, 3)
    ]
    fit = scm.fit(SimulationResults({"runs": rows}))
    assert fit.covariance == "CR1 by seed"
    assert fit.equations["y"]["coefficients"]["x"] == pytest.approx(2)
    assert fit.equations["y"]["standard_errors"]["x"] == pytest.approx((5 / 12) ** 0.5)
    for bad in (rows[1:], [*rows, rows[0]], [{**rows[0], "rejections": 1}, *rows[1:]]):
        with pytest.raises(ValueError):
            scm.fit(SimulationResults({"runs": bad}))


def test_question_and_review():
    h = Hypothesis("Practice helps.", vary={"days": [0, 1, 2]}, measure=["score"])
    assert h.propose(Model("test", canned_response="positive")).paths == {
        "score": {"days": "positive"}
    }
    with pytest.raises(ValueError, match="needs parents"):
        h.propose(Model("test", canned_response="omit"))
    with pytest.raises(ValueError, match="Unbound"):
        h.scm().design(auction())


def test_private_policy_and_clock():
    answer = strategies(Model("test", canned_response="120")).run()
    assert len(answer.rows["decisions"]) == 21
    assert all(
        set(d["scenario"]) == {"seat", "budget"} for d in answer.rows["decisions"]
    )
    assert all(r["limit"] == min(120, r["param.budget"]) for r in answer.rows["runs"])
    plan = hypothesis().scm().design(auction())
    assert plan.run_count == 343
    assert (
        replace(plan, axes={"budget1": [50], "budget2": [50], "budget3": [350]})
        .run()
        .rows["runs"][0]["final_price"]
        == 50
    )


@pytest.mark.skipif(os.getenv("EDSL_TEST_RUST") != "1", reason="requires Rust")
def test_auction_all_cells():
    scm = hypothesis().scm()
    plan = scm.design(auction())
    results = plan.run(backend="rust")
    assert all(
        r["final_price"] == sorted(r["param." + x] for x in scm.hypothesis.vary)[1]
        for r in results.rows["runs"]
    )
    fit = scm.fit(results)
    assert fit.n == 343
    assert fit.predict(budget1=200, budget2=200, budget3=200)[
        "final_price"
    ] == pytest.approx(200)
