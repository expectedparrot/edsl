"""Reference calculations for compiled simulated moments and IV GMM."""

from dataclasses import replace
import json
import math
import os

import pytest

from edsl.examples.shared_state.equilibrium import inventory
from edsl.examples.shared_state.moment_estimation import (
    demand_fit,
    market_data,
    pricing_experiment,
    service_times,
)
from edsl.sharedstate import (
    Call,
    Command,
    Equilibrium,
    GMM,
    Machine,
    Moment,
    Param,
    Simulation,
    StateType as T,
    View,
    arg,
    assign,
    field,
    state_field,
)

rust = pytest.mark.skipif(os.getenv("EDSL_TEST_RUST") != "1", reason="requires Rust")


def location():
    machine = Machine(
        "Location",
        {},
        {"value": state_field(T.number(), 0.0)},
        {"predict": Command({"mu": T.number()}, (assign("value", arg("mu")),))},
        {"predicted": [field("value")] * 4, "flat": [1.0] * 4},
    )
    s = Simulation(
        {"m": machine},
        [Call("m", "predict", {"mu": Param("mu")})],
        max_rounds=1,
        parameters=dict(mu=2.5),
        record={k: View("m", k) for k in machine.view},
    )
    return GMM(
        s,
        dict(mu=(0.0, 5.0)),
        (
            Moment("predicted", [0.0, 0.0, 2.0, 2.0]),
            Moment("predicted", [1.0, 5.0, 1.0, 5.0]),
        ),
        weights=[[3.0, 0.5], [0.5, 1.0]],
        two_step=True,
    )


def test_spec():
    p = location()
    assert json.loads(GMM.from_json(p.to_json()).to_json()) == json.loads(p.to_json())
    for bad in (
        replace(p, bounds={"bad": (0.0, 1.0)}),
        replace(p, bounds={"mu": (0.0, 1.0)}),
        replace(p, weights=[[1.0, 0.0], [1.0, 1.0]]),
        replace(p, weights=[[1.0]]),
        replace(p, moments=()),
        replace(p, moments=(Moment("bad"),)),
        replace(p, moments=(Moment("predicted", instrument="bad"),)),
        replace(p, moments=(Moment("predicted", target=math.nan),)),
        replace(p, moments=(Moment("predicted", index=-1),)),
        replace(p, ridge=-0.1),
        replace(p, tolerance=0.0),
        replace(p, max_iterations=False),
        replace(p, model=p.model.grid(mu=[2.0])),
        GMM(inventory(), dict(forecast=(0.0, 5.0)), (Moment("demand"),)),
        replace(service_times(), moments=(Moment("time"),)),
    ):
        with pytest.raises(ValueError):
            bad.validate()
    with pytest.raises(ValueError, match="Rust"):
        p.fit(backend="python")


@rust
@pytest.mark.parametrize("optimize", [False, True])
def test_closed_form_two_step(optimize):
    # Targets have means 1 and 3, variances 1 and 4, zero covariance.
    # Initial W gives row sums 3.5 and 1.5. Efficient W is diag(1, .25).
    p = location()
    c = p.compile(optimize=optimize)
    assert c.is_typed == optimize
    fit = c.run()
    assert fit.rows["converged"]
    first, second = fit.rows["stages"]
    assert first["parameters"]["mu"] == pytest.approx(1.6)
    assert second["weights"] == [[1.0, 0.0], [0.0, 0.25]]
    assert fit.estimates["mu"] == pytest.approx(1.4)
    assert fit.rows["objective"] == pytest.approx(0.8)
    assert fit.rows["standard_errors"]["mu"] == pytest.approx(math.sqrt(0.2))
    assert fit.rows["covariance"][0][0] == pytest.approx(0.2)
    assert fit.fitted().parameters == fit.estimates and p.model.parameters["mu"] == 2.5
    assert len(fit.moments) == 2 and len(fit.iterations) > 1
    assert json.loads(fit.to_json()) == fit.rows


@rust
def test_rank_and_boundary():
    p = replace(location(), two_step=False, weights=None)
    flat = replace(p, moments=(Moment("flat"),)).fit()
    assert flat.rows["status"] == "rank_deficient"
    assert not flat.rows["converged"] and flat.rows["standard_errors"] is None
    bound = replace(p, moments=(Moment("predicted", 7.0, index=1),)).fit()
    assert bound.estimates == {"mu": 5.0}
    assert bound.rows["boundary"] == ["mu"] and bound.rows["standard_errors"] is None
    budget = replace(p, max_iterations=1).fit()
    assert budget.rows["status"] == "max_iterations"


@rust
def test_failures():
    p = location()
    with pytest.raises(RuntimeError, match="Singular moment covariance"):
        replace(p, moments=p.moments[:1] * 2).fit()
    with pytest.raises(RuntimeError, match="Misaligned"):
        replace(p, moments=(Moment("predicted", [1.0]),), weights=None).fit()
    with pytest.raises(RuntimeError, match="positive definite"):
        replace(p, weights=[[1.0, 2.0], [2.0, 1.0]]).fit()
    shop = inventory()
    nested = replace(shop, convergence=replace(shop.convergence, max_iterations=1))
    with pytest.raises(RuntimeError, match="Inner equilibrium failed"):
        GMM(nested, {"potential": (4.0, 12.0)}, (Moment("demand", 7.0),)).fit()


@rust
def test_simulated_moments():
    p = service_times()
    c = p.compile()
    fit = c.run(workers=2)
    assert fit.rows == c.run(workers=1).rows
    assert fit.rows["converged"]
    assert fit.rows["observations"] == p.simulation.repetitions
    assert fit.rows["validation_seed"] == p.simulation.seed + p.simulation.repetitions
    assert fit.estimates == pytest.approx(dict(setup=2.0, width=3.0), abs=0.08)
    assert fit.rows["objective"] < 1e-14
    assert 0.0 < fit.rows["validation_objective"] < 0.1


@rust
def test_demand_inversion():
    records = market_data()
    assert all(set(row) == {"a", "b", "z", "price_a", "price_b"} for row in records)
    p = demand_fit(records)
    fit = GMM.from_json(p.to_json()).fit()
    assert fit.rows["converged"]
    assert fit.estimates == pytest.approx(dict(alpha=1.1, spread=0.38), abs=1e-7)
    assert isinstance(fit.fitted(), Equilibrium)
    assert len(fit.rows["stages"]) == 2
    assert fit.rows["observations"] == len(records)
    assert fit.rows["trials"] > fit.rows["evaluations"]
    assert all(abs(row["training"]) < 1e-8 for row in fit.rows["moments"])
    assert fit.rows["validation_objective"] == fit.rows["objective"]
    prices = pricing_experiment(fit)
    assert prices["inversion"]["costs"] == pytest.approx([0.4, 0.7], abs=1e-8)
    assert all(
        after > before
        for after, before in zip(
            prices["merger"]["prices"], prices["baseline"]["prices"]
        )
    )
    assert prices["merger"]["surplus"] < prices["baseline"]["surplus"]
