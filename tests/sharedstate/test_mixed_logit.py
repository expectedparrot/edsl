"""Persistent random coefficients and observed panel likelihood."""

import json
import math
import os
import subprocess

import pytest

from edsl.examples.shared_state.mixed_hiring import (
    FEATURES,
    MEANS,
    OUTSIDE,
    SPREAD,
    estimate,
    experiment,
    offers,
    summarize,
)
from edsl.sharedstate import (
    ChoiceModel,
    MixedLogit,
    MultinomialLogit,
    Process,
    Resource,
    Runtime,
    Simulation,
    arg,
    local,
    map_sequence,
)


def model():
    return MixedLogit(MEANS, {"specialist": SPREAD}, outside_option=OUTSIDE)


def test_transport_and_persistent_tastes():
    m = model()
    copy = ChoiceModel.from_json(m.to_json())
    assert copy.to_dict() == m.to_dict() == MixedLogit.from_dict(m.to_dict()).to_dict()
    tastes = m.for_actor("firm", seed=7).coefficients
    assert tastes == copy.for_actor("firm", seed=7).coefficients
    assert tastes["price_premium"] == MEANS["price_premium"]
    assert tastes["hire"] == MEANS["hire"]
    assert (
        tastes["specialist"] != m.for_actor("next", seed=7).coefficients["specialist"]
    )
    assert (
        tastes["specialist"] != m.for_actor("firm", seed=8).coefficients["specialist"]
    )
    m.stddevs.clear()
    assert m.stddevs == {"specialist": SPREAD}
    with pytest.raises(ValueError):
        MultinomialLogit.from_dict(m.to_dict())
    for invalid in (dict(version=True), dict(path="any"), dict(type="unknown")):
        with pytest.raises(ValueError):
            ChoiceModel.from_dict({**m.to_dict(), **invalid})


@pytest.mark.parametrize(
    "sd", [{"unknown": 0.5}, {"hire": -1}, {"hire": True}, {"hire": math.inf}, None]
)
def test_invalid_spread(sd):
    with pytest.raises(ValueError):
        MixedLogit(MEANS, sd)


def test_live_actor_input_and_multiple_random_features():
    m = MixedLogit(MEANS, {"specialist": 0.7, "hire": 1.3}, outside_option=OUTSIDE)
    menu = offers(32, 23)
    keys = ["a", "b", "c"]
    draws = map_sequence(
        keys,
        item="mixed",
        value_expr=m.choose(arg("menu"), actor=local("mixed"), seed=3, key="job"),
    )
    observed = Runtime().evaluate(draws, {"input": {"menu": menu}})
    assert observed == [m.sample(menu, actor=k, seed=3, key="job") for k in keys]
    assert m.probabilities([]) == pytest.approx({"no_hire": 1})
    assert sum(m.probabilities(menu).values()) == pytest.approx(1)
    assert len({m.sample(menu, actor="a", seed=2, key=str(i)) for i in range(30)}) > 1


def test_joint_probability_integrates_once_per_person():
    # With equal means and a symmetric taste distribution the marginal is
    # exactly 1/2. Independent quadrature via Simpson's rule gives E[p²].
    m = MixedLogit({"x": 0}, {"x": 1})
    menu = [dict(id="a", x=1), dict(id="b", x=0)]
    assert m.probabilities(menu) == pytest.approx(dict(a=0.5, b=0.5))

    def moment(z):
        return math.exp(-z * z / 2) / math.sqrt(2 * math.pi) / (1 + math.exp(-z)) ** 2

    h = 16 / 1000
    same = (
        h
        / 3
        * sum(
            (1 if i in (0, 1000) else 2 if i % 2 == 0 else 4) * moment(-8 + i * h)
            for i in range(1001)
        )
    )
    for actors, expected in ((["A", "B"], 0.25), (["A", "A"], same)):
        ll = m.log_likelihood([menu, menu], ["a", "a"], actor_ids=actors, order=45)
        assert math.exp(ll) == pytest.approx(expected, abs=1e-10)
    ll = m.log_likelihood(
        [menu] * 4, ["a", "a", "a", "b"], actor_ids=[0, 1, 0, 1], order=45
    )
    assert math.exp(ll) == pytest.approx(same * (0.5 - same), abs=1e-10)


def test_zero_spread_and_variable_size_menus():
    m = MixedLogit(MEANS, {"hire": 0}, outside_option=OUTSIDE)
    pooled = MultinomialLogit(MEANS, outside_option=OUTSIDE)
    menus = [offers(30, 35), [], offers(32, 22)[:1]]
    winners = ["specialist", "no_hire", "generalist"]
    assert m.for_actor("a", seed=12).to_dict() == pooled.to_dict()
    ll = sum(math.log(pooled.probabilities(a)[b]) for a, b in zip(menus, winners))
    assert m.log_likelihood(menus, winners, actor_ids=["a", "a", "b"]) == pytest.approx(
        ll
    )
    with pytest.raises(ValueError, match="actor ID"):
        m.log_likelihood(menus, winners, actor_ids=["a"])
    with pytest.raises(ValueError, match="Ambiguous"):
        m.log_likelihood(menus, winners, actor_ids=[1, "1", 2])
    with pytest.raises(ValueError, match="quadrature"):
        model().probabilities(menus[0], order=1)


def test_fit_synthetic_panel_and_node_sensitivity():
    pytest.importorskip("scipy.optimize")
    fitted = estimate(25)
    assert fitted.means == pytest.approx(MEANS, abs=0.12)
    assert fitted.stddevs == pytest.approx({"specialist": SPREAD}, abs=0.15)
    refined = estimate(45)
    assert fitted.means == pytest.approx(refined.means, abs=0.01)
    assert fitted.stddevs == pytest.approx(refined.stddevs, abs=0.01)


def test_invalid_fit():
    pytest.importorskip("scipy.optimize")
    for random_features in ([], ["absent"], ["hire", "hire"], "hire"):
        with pytest.raises(ValueError, match="random feature"):
            MixedLogit.fit(
                [offers(20, 30)],
                ["generalist"],
                actor_ids=[1],
                features=FEATURES,
                random_features=random_features,
            )
    with pytest.raises(ValueError, match="identified"):
        MixedLogit.fit(
            [offers(20, 30)],
            ["generalist"],
            actor_ids=[1],
            features=FEATURES,
            random_features=["hire"],
        )


def _checked(plan):
    p = Simulation.from_json(plan.to_json())
    assert p.to_dict() == plan.to_dict()
    result = p.run().rows
    assert all(r["rejections"] == 0 for r in result["runs"])
    compiler = p.compile(optimize=True)
    assert compiler.is_typed
    if os.getenv("EDSL_TEST_RUST") == "1":
        assert p.run(backend="rust").rows == result
        assert (
            json.loads(
                subprocess.check_output(
                    [compiler.build(), "--require-typed", "--workers", "2"]
                )
            )
            == result
        )
    return result["runs"]


def test_paired_processes_across_resource_grids():
    m = model()
    menu = offers(30, 30)
    employer = (
        Process("firm")
        .request("desk")
        .wait(1)
        .choose("pool", model=m, save_as="first")
        .release("desk")
        .wait(2)
        .choose("pool", model=m, save_as="second")
        .finish()
    )
    p = Simulation(
        processes={"firms": employer},
        resources={"desk": Resource()},
        population=[dict(pool=menu), dict(pool=menu), dict(pool=[])],
    )
    rows = _checked(p.grid(desks=[1, 3]).replicate(3))
    assert rows[0]["first"][1]["time"] != rows[3]["first"][1]["time"]
    for r in rows:
        for key in ("first", "second"):
            for d in r[key]:
                i = d["job"]
                assert d["choice"] == m.sample(
                    menu if i < 2 else [],
                    actor=f"firms:{i}",
                    seed=r["seed"],
                    key=f"choose.firms.{key}:{i}",
                )


@pytest.mark.skipif(os.getenv("EDSL_TEST_RUST") != "1", reason="Rust integration")
def test_repeat_rate_matches_integrated_prediction():
    m = model()
    menu = offers(30, 30)
    plan = experiment(m)
    rows = plan.run(backend="rust", optimize=True).rows["runs"]
    summary = summarize(m, rows)
    assert summary["trials"] == 5000
    same = sum(
        math.exp(m.log_likelihood([menu] * 2, [k] * 2, actor_ids=[1, 1], order=51))
        for k in summary["shares"]
    )
    assert summary["simulated_repeat"] == pytest.approx(same, abs=0.025)
    assert same > summary["independent_repeat"] + 0.08
