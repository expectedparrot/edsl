"""Whole-plan specialization, fallback boundaries and cross-backend agreement."""

import json
import os
import subprocess
from dataclasses import replace

import pytest

from edsl.examples.shared_state.simulation_plans import epidemic, market, opinions
from edsl.sharedstate import (
    Call,
    Command,
    Machine,
    Param,
    Simulation,
    View,
    arg,
    assign,
    constant,
    field,
    require,
    state_field,
)
from edsl.sharedstate import (
    StateType as T,
)


def transfer(*, guard=False):
    effects = (assign("a", field("b")), assign("b", field("a")))
    if guard:
        effects += (require(field("b") > 0, code="empty"),)
    m = Machine(
        "Swap",
        {},
        dict(a=state_field(T.integer(), 1), b=state_field(T.integer(), 2)),
        {"swap": Command({}, effects)},
        dict(a=field("a"), b=field("b")),
    )
    return Simulation({"m": m}, [Call("m", "swap")], 3)


def test_opt_in_and_general_fallback(tmp_path):
    plan = transfer()
    assert not plan.compile().is_typed
    optimized = plan.compile(optimize=True)
    assert optimized.is_typed
    assert not replace(plan, trace=True).compile(optimize=True).is_typed
    assert not transfer(guard=True).compile(optimize=True).is_typed
    assert Simulation.from_json(plan.to_json()).compile(optimize=True).is_typed
    optimized.write(tmp_path / "project")
    source = (tmp_path / "project" / "src" / "plan.rs").read_text()
    assert "struct State0" in source
    assert "fn specialized()" in source
    with pytest.raises(ValueError, match="rust"):
        plan.run(optimize=True)


rust = pytest.mark.skipif(
    os.getenv("EDSL_TEST_RUST") != "1", reason="requires Rust builds"
)


@rust
@pytest.mark.parametrize(
    "plan",
    [
        transfer(),
        epidemic().grid(chance=[0, 50, 100]),
        replace(opinions().grid(weight=[0.0, 0.5, 1.0]), history=False),
        opinions("sequential"),
        market(),
    ],
)
def test_native_loops(plan):
    plan = replace(plan, repetitions=2, seed=13)
    expected = plan.run().rows
    c = plan.compile(optimize=True)
    assert c.is_typed
    out = subprocess.check_output([c.build(), "--require-typed"])
    assert json.loads(out) == expected


@rust
def test_bad_parameter_does_not_bypass_validation():
    m = Machine(
        "Bounds",
        {},
        {"x": state_field(T.integer(), 0)},
        {"set": Command({"n": T.integer(minimum=0)}, (assign("x", arg("n")),))},
        {"x": field("x")},
    )
    plan = Simulation(
        {"m": m},
        [Call("m", "set", {"n": Param("n")})],
        1,
        parameters={"n": 1},
        record={"x": View("m", "x")},
    ).grid(n=[2, -1])
    c = plan.compile(optimize=True)
    assert c.is_typed
    with pytest.raises(RuntimeError, match="Compiled simulation failed"):
        c.run()


@rust
def test_fallback_restarts_cleanly_on_missing_map_key():
    m = Machine(
        "Lookup",
        {"one": {"x": 3}},
        {"n": state_field(T.integer(), 0)},
        {"step": Command({}, (assign("n", field("n") + 1),))},
        {"n": field("n"), "missing": constant("one").get("absent")},
    )
    plan = Simulation({"m": m}, [Call("m", "step")], 2)
    c = plan.compile(optimize=True)
    assert c.is_typed
    assert c.run().rows == plan.run().rows
    assert (
        subprocess.run([c.build(), "--require-typed"], capture_output=True).returncode
        != 0
    )


@rust
def test_exact_mixed_comparison_and_fallback():
    limit = 2**53
    m = Machine(
        "Numbers",
        {},
        {"x": state_field(T.integer(), limit)},
        {"step": Command({}, (assign("x", field("x") + 1),))},
        {"larger": field("x") > float(limit)},
    )
    plan = Simulation({"m": m}, [Call("m", "step")], 1)
    c = plan.compile(optimize=True)
    assert c.is_typed
    assert [r["m.larger"] for r in c.run().rows["rounds"]] == [False, True]


@rust
def test_lookup_order_uses_matching_keys_only():
    from edsl.sharedstate import local, map_sequence

    key = 'a "quoted" identifier Ω'
    keys = ["b", key]
    m = Machine(
        "Order",
        {"keys": keys, "table": {key: 1, "b": 2}},
        {"results": state_field(T.sequence(T.integer()), [])},
        {
            "scan": Command(
                {},
                (
                    assign(
                        "results",
                        map_sequence(
                            constant("keys"),
                            item="k",
                            value_expr=constant("table").indexed_get(local("k")),
                        ),
                    ),
                ),
            )
        },
        {"values": field("results")},
    )
    plan = Simulation({"m": m}, [Call("m", "scan")], 1)
    c = plan.compile(optimize=True)
    assert c.is_typed
    out = json.loads(subprocess.check_output([c.build(), "--require-typed"]))
    assert out == plan.run().rows
