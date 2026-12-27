"""Reprice an already compiled simulation without rebuilding the schedule."""

import os

import pytest
from edsl.sharedstate import (
    Call,
    Command,
    Machine,
    Param,
    Simulation,
    StateType as T,
    View,
    arg,
    assign,
    field,
    state_field,
)


def weighted():
    m = Machine(
        "Weight",
        {},
        {"value": state_field(T.number(), 0.0)},
        {
            "step": Command(
                {
                    "weights": T.sequence(T.number()),
                    "index": T.integer(),
                    "factor": T.number(),
                },
                (assign("value", arg("weights").at(arg("index")) * arg("factor")),),
            )
        },
        {"value": field("value")},
    )
    return Simulation(
        {"m": m},
        [Call("m", "step", {k: Param(k) for k in ("weights", "index", "factor")})],
        max_rounds=1,
        parameters=dict(weights=[2.0, 3.0], index=0, factor=1.0),
        record={"value": View("m", "value")},
        history=False,
    )


@pytest.mark.skipif(os.getenv("EDSL_TEST_RUST") != "1", reason="requires Rust")
@pytest.mark.parametrize("optimize", [False, True])
def test_reprice_worker(optimize):
    plan = weighted().grid(factor=[1.0, 2.0])
    c = plan.compile(optimize=optimize)
    assert c.is_typed == optimize
    with c.worker() as w:
        rows = w.run(parameters=dict(index=1, weights=[5.0, 7.0])).rows["runs"]
        assert [r["value"] for r in rows] == [7.0, 14.0]
        assert rows[0]["param.weights"] == [5.0, 7.0]
        for bad in (
            dict(factor=9.0),
            dict(weights=[1.0]),
            dict(weights=[1.0, 2]),
            dict(index=True),
            dict(unknown=1),
            dict(index=2.0),
        ):
            with pytest.raises(RuntimeError, match="Invalid parameter override"):
                w.run(parameters=bad)
        with pytest.raises(ValueError):
            w.run(parameters={"weights": [float("nan"), 0.0]})
        assert w.run().rows["runs"][0]["value"] == 2.0
