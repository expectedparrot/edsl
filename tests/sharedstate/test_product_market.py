"""Economic and numerical checks on the declarative differentiated-products model."""

from dataclasses import replace
from itertools import product
import math
import os

import pytest

from edsl.examples.shared_state.product_market import BuyerType, example, experiment
from edsl.sharedstate import Equilibrium

rust = pytest.mark.skipif(os.getenv("EDSL_TEST_RUST") != "1", reason="requires Rust")


def test_inversion_inputs():
    market = example()
    for invalid in ([0.5, 0.2, 0.3], [0.0, 0.1, 0.2], [0.1, 0.2], [math.nan, 0.3, 0.2]):
        with pytest.raises(ValueError):
            market.problem(prices=[1.0, 2.0, 3.0], shares=invalid)
    with pytest.raises(ValueError):
        market.problem(shares=[0.1, 0.2, 0.3])
    with pytest.raises(ValueError):
        replace(market, types=(BuyerType(0.5, 1.0, (0.0, 0.0, 0.0)),)).problem()
    model = market.problem()
    assert model.compile().is_typed
    assert Equilibrium.from_json(model.to_json()).to_dict() == model.to_dict()


@rust
def test_recovery_and_counterfactual():
    market = example()
    results = experiment(market, (0, 0, 2))
    before, fit, after = results["baseline"], results["inversion"], results["merger"]
    for key in ["prices", "quality", "costs", "share"]:
        assert fit[key] == pytest.approx(before[key], abs=1e-9)
    for row in results.values():
        assert sum(row["share"]) + row["outside"] == pytest.approx(1.0)
        assert max(map(abs, row["gradient"])) < 1e-10
        assert row["residual"] < 1e-11
    assert after["prices"][0] > before["prices"][0]
    assert after["prices"][1] > before["prices"][1]
    assert after["share"][2] > before["share"][2]
    assert after["surplus"] < before["surplus"]


@rust
def test_price_derivatives_and_joint_deviations():
    market = replace(example(), owners=(0, 0, 2))
    problem = market.problem()
    fit = problem.solve()
    assert fit.rows["solutions"][0]["converged"]
    prices = fit.fitted().parameters["prices"]
    compiled = problem.simulation.compile(optimize=True)
    assert compiled.is_typed
    with compiled.worker() as worker:

        def evaluate(*changes):
            new_prices = [p + dp for p, dp in zip(prices, changes, strict=True)]
            return worker.run(parameters={"prices": new_prices}).rows["runs"][0]

        base = evaluate(0.0, 0.0, 0.0)
        for j in range(3):
            h = 1.0e-5
            up = evaluate(*(h if j == k else 0.0 for k in range(3)))
            down = evaluate(*(-h if j == k else 0.0 for k in range(3)))
            for k in range(3):
                delta = (up["share"][k] - down["share"][k]) / (2 * h)
                assert delta == pytest.approx(base["derivatives"][j][k], abs=1e-9)
        changes = (-0.5, -0.2, -0.05, 0.0, 0.05, 0.2, 0.5)
        for x, y in product(changes, repeat=2):
            row = evaluate(x, y, 0.0)
            assert sum(row["profit"][:2]) <= sum(base["profit"][:2]) + 1e-12
        for z in changes:
            assert evaluate(0.0, 0.0, z)["profit"][2] <= base["profit"][2] + 1e-12
        # The pre-merger marginal costs aren't available during inversion.
        # Recover the costs even with within-firm cross-price effects.
        observed = replace(market, costs=(), quality=())
        recovered = observed.problem(prices=prices, shares=base["share"]).solve()
        assert recovered.rows["solutions"][0]["converged"]
        assert recovered.fitted().parameters["costs"] == pytest.approx(
            market.costs, abs=1e-9
        )


@rust
def test_homogeneous_demand():
    # With a single buyer type, s_j / s_0 = exp(quality_j - price_j).
    market = replace(example(), types=(BuyerType(1.0, 1.0, (0.0, 0.0, 0.0)),))
    fit = market.problem().solve()
    row = fit.rows["solutions"][0]
    assert row["converged"]
    shares = row["report"]["share"][0]
    outside = row["report"]["outside"][0]
    for p, s, q, c in zip(
        row["parameters"]["prices"], shares, market.quality, market.costs
    ):
        assert math.log(s / outside) == pytest.approx(q - p, abs=1e-10)
        assert p - c == pytest.approx(1 / (1 - s), abs=1e-10)
