"""Check economic invariants, solver boundaries and independent validation."""

from dataclasses import replace
import os

import pytest

from edsl.examples.shared_state.equilibrium import inventory, routes
from edsl.sharedstate import (
    BestResponse,
    Call,
    Command,
    EmpiricalCDF,
    Equilibrium,
    FixedPoint,
    Machine,
    Param,
    Regret,
    Simulation,
    StateType as T,
    View,
    arg,
    assign,
    choose,
    current_value,
    field,
    state_field,
)

rust = pytest.mark.skipif(os.getenv("EDSL_TEST_RUST") != "1", reason="requires Rust")


def test_definition():
    for model in (routes(), inventory()):
        assert Equilibrium.from_json(model.to_json()).to_dict() == model.to_dict()
    s = inventory()
    bad = [
        replace(s, strategies=(), updates=()),
        s.grid(stock=[4.0]),
        replace(s, strategies=(BestResponse("seller", "profit", {"stock": [4]}),)),
        replace(s, strategies=(BestResponse("seller", "profit", {"stock": [6.0]}),)),
        replace(s, strategies=(BestResponse("seller", "unknown", {"stock": [4.0]}),)),
        replace(s, updates=(FixedPoint("forecast", "demand", rate=0.0),)),
        replace(s, report=("missing",)),
        replace(s, convergence=Regret(tolerance=-1)),
        replace(
            routes(), strategies=(BestResponse("a", "payoff", {"route": [0.0]}, 6),)
        ),
        replace(
            routes(),
            updates=(EmpiricalCDF("route", "payoff", points=3),),
            strategies=(),
        ),
    ]
    for model in bad:
        with pytest.raises(ValueError):
            model.validate()
    with pytest.raises(ValueError, match="Rust"):
        s.solve(backend="python")


@rust
def test_congestion():
    fit = routes().grid(toll=[0.0, 2.0, 4.0]).solve()
    assert [sum(fit.fitted(i).parameters["route"]) for i in range(3)] == [3, 2, 1]
    for row in fit.rows["solutions"]:
        assert row["status"] == "converged" and row["regret"] == 0
    assert len(fit.solutions) == 3
    assert len(fit.iterations) > 3 and len(fit.responses) > 0
    assert all(
        r["gain"] <= 0 and r["se"] is None
        for r in fit.rows["responses"]
        if r["phase"] == "validation"
    )
    fit.fitted().parameters["route"][0] = 99.0
    assert fit.fitted().parameters["route"][0] != 99.0


@rust
@pytest.mark.parametrize("optimize", [True, False])
def test_inventory(optimize):
    fit = inventory().grid(potential=[6.0, 8.0, 10.0]).solve(optimize=optimize)
    for row in fit.rows["solutions"]:
        assert row["converged"]
        assert row["parameters"]["stock"] == row["environment"]["potential"]
        assert row["parameters"]["forecast"] == pytest.approx(
            row["parameters"]["stock"], abs=1e-5
        )


def game(**vectors):
    inputs = dict(
        a=T.integer(),
        b=T.integer(),
        f=T.number(),
        **{k: T.sequence(T.number()) for k in vectors}
    )
    same = arg("a") == arg("b")
    fields = {
        "one": choose(same, 1.0, 0.0),
        "two": choose(same, 0.0, 1.0),
        "future": choose(current_value("seed") == "0", 0.0, 1.0),
    }
    m = Machine(
        "Game",
        {},
        {k: state_field(T.number(), 0.0) for k in fields},
        {
            "play": Command(
                inputs,
                tuple(assign(k, v) for k, v in fields.items()),
            )
        },
        {k: field(k) for k in fields},
    )
    return Simulation(
        {"m": m},
        [Call("m", "play", {k: Param(k) for k in inputs})],
        max_rounds=1,
        parameters=dict(a=0, b=0, f=0.0, **vectors),
        record={k: View("m", k) for k in fields},
    )


@rust
@pytest.mark.parametrize("budget,status", [(8, "cycle"), (2, "max_iterations")])
def test_matching_pennies(budget, status):
    fit = Equilibrium(
        game(),
        strategies=(
            BestResponse("a", "one", {"a": [0, 1]}),
            BestResponse("b", "two", {"b": [0, 1]}),
        ),
        convergence=Regret(max_iterations=budget),
    ).solve()
    row = fit.rows["solutions"][0]
    assert row["status"] == status and not row["converged"]
    assert row["regret"] == 1.0


@rust
def test_holdout():
    fit = Equilibrium(
        game(), updates=(FixedPoint("f", "future"),), report=("future",)
    ).solve()
    row = fit.rows["solutions"][0]
    assert row["status"] == "validation_failed" and not row["converged"]
    assert row["train_residual"] == 0 and row["residual"] == 1
    assert row["report"] == {"future": [1.0]}
    assert fit.fitted().parameters["f"] == 0.0


@rust
def test_cdf_and_vector():
    s = game(cdf=[0.0] * 6, area=[0.0] * 6, avg=[0.0] * 4).replicate(2)
    m = s.machine("m")
    m = replace(
        m, view={**m.view, "samples": [0.0, 1.0, -1.0, 2.0], "labels": [0, 0, 1, 1]}
    )
    s = replace(
        s,
        machines={"m": m},
        record={**s.record, **{k: View("m", k) for k in ("samples", "labels")}},
    )
    problem = Equilibrium(
        s,
        updates=(
            EmpiricalCDF(
                "cdf", "samples", rate=1.0, points=3, group="labels", integral="area"
            ),
            FixedPoint("avg", "samples", rate=1.0),
        ),
        strategies=(BestResponse("both", "one", dict(a=[0, 1], b=[0, 1])),),
    )
    fit = problem.solve()
    p = fit.fitted().parameters
    assert p["avg"] == [0.0, 1.0, -1.0, 2.0]
    assert p["cdf"] == [0.0, 0.5, 1.0, 0.5, 0.5, 0.5]
    assert p["area"] == [0.0, 0.25, 1.0, 0.0, 0.5, 1.0]
    assert len(fit.rows["responses"]) == 8
    assert all(r["se"] == 0.0 for r in fit.rows["responses"])
