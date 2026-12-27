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
    assert transfer(guard=True).compile(optimize=True).is_typed
    assert Simulation.from_json(plan.to_json()).compile(optimize=True).is_typed
    optimized.write(tmp_path / "project")
    source = (tmp_path / "project" / "src" / "plan.rs").read_text()
    assert "struct State0" in source
    assert "fn specialized(" in source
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
        transfer(guard=True),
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
    assert c.run(workers=1, columns=True).to_results().rows == expected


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


def teams(roster):
    """A reassignment takes effect after the current dispatch selects its team."""
    from edsl.sharedstate import filter_items, local, put

    team = field("assignment")
    selected = filter_items(
        constant("staff"),
        item="person",
        predicate=team.indexed_get(local("person")) == arg("team"),
    )
    m = Machine(
        "Dispatch",
        {"staff": roster},
        {
            "assignment": state_field(T.map(), {"a": "blue", "b": "red", "c": "blue"}),
            "selected": state_field(T.sequence(T.text()), []),
        },
        {
            "dispatch": Command(
                {"team": T.text()},
                (put("assignment", "b", arg("team")), assign("selected", selected)),
            )
        },
        {"selected": field("selected")},
    )
    return Simulation(
        {"office": m},
        [Call("office", "dispatch", {"team": Param("team")})],
        2,
        parameters={"team": "blue"},
        repetitions=3,
    ).grid(team=["blue", "red", "new"])


@pytest.mark.parametrize(
    "roster,indexed", [(["c", "b", "a"], True), (["b", "a", "a"], False)]
)
def test_group_lookup_selection(tmp_path, roster, indexed):
    plan = teams(roster)
    c = plan.compile(optimize=True)
    assert c.is_typed
    c.write(tmp_path / "project")
    code = (tmp_path / "project" / "src" / "plan.rs").read_text()
    assert ("GroupIndex::new(" in code) == indexed
    if os.getenv("EDSL_TEST_RUST") == "1":
        expected = plan.run().rows
        assert (
            json.loads(
                subprocess.check_output(
                    [c.build(), "--require-typed", "--workers", "4"]
                )
            )
            == expected
        )
        assert c.run(columns=True, workers=3).to_results().rows == expected


@pytest.mark.parametrize("optimize", [True, False])
@rust
def test_worker_resets_state_and_preserves_order(optimize):
    plan = replace(
        epidemic().grid(chance=[0, 50, 100]), repetitions=3, trace=not optimize
    )
    compiled = plan.compile(optimize=optimize)
    expected = compiled.run(workers=1).rows
    assert expected == plan.run().rows
    with compiled.worker(workers=4) as worker:
        columns = worker.run(columns=True)
        assert columns.to_results().rows == expected
        for table, rows in expected.items():
            assert list(columns.columns[table]) == (list(rows[0]) if rows else [])
        assert len(columns.runs) == plan.run_count
        assert worker.run(seed=87).rows == plan.run(seed=87).rows
        with pytest.raises(ValueError, match="seed"):
            worker.run(seed=2**63 - 1)
        assert worker.run().rows == expected
    with pytest.raises(RuntimeError, match="closed"):
        worker.run()


def test_worker_options():
    compiled = transfer().compile()
    for n in (0, False, -1, 1.5):
        with pytest.raises(ValueError, match="workers"):
            compiled.run(workers=n)
    with pytest.raises(ValueError, match="columns"):
        compiled.run(columns=1)
    with pytest.raises(ValueError, match="rust"):
        transfer().run(workers=2)


@rust
def test_sparse_numeric_keys_survive_compaction_and_reinsertion():
    from edsl.sharedstate import Sweep, expr, fold, local, put

    keys = ["-1", "01", "0", "1", "1048575", "1048576", "east", "Σ"] + [
        str(i) for i in range(2, 90)
    ]
    table = field("inventory")
    inputs = {"id": T.text()}
    # Delete enough keys to compact, then reinsert a subset in reverse order.
    removed = keys[10:80] + ["1", "east"]
    restored = removed[::-3]
    machine = Machine(
        "Inventory",
        {
            "stock": dict(zip(keys, range(len(keys)))),
            "retired": removed,
            "incoming": restored,
        },
        {"inventory": state_field(T.map(), constant("stock"))},
        {
            "retire": Command(
                inputs, (assign("inventory", table.without_key(arg("id"))),)
            ),
            "add": Command(inputs, (put("inventory", arg("id"), 7),)),
        },
        {
            "retired": constant("retired"),
            "incoming": constant("incoming"),
            "values": table.values(),
            "stock": table,
            "one": table.indexed_get(expr("concat", 1), -1),
            "negative": table.indexed_get(expr("concat", -1)),
            "total": fold(
                table.values(),
                0,
                item="v",
                accumulator="s",
                body=local("s") + local("v"),
            ),
        },
    )
    plan = Simulation(
        {"store": machine},
        [
            Sweep("store", "retire", View("store", "retired")),
            Sweep("store", "add", View("store", "incoming")),
        ],
        2,
    )
    expected = plan.run().rows
    binary = plan.compile(optimize=True).build()
    actual = json.loads(subprocess.check_output([binary, "--require-typed"]))
    assert actual == expected
    for a, b in zip(actual["rounds"], expected["rounds"]):
        assert list(a["store.stock"]) == list(b["store.stock"])


@rust
def test_dense_integer_projection_preserves_identity_defaults_and_updates():
    from edsl.sharedstate import expr, put

    def key(n):
        return expr("concat", n)

    values = field("weights")
    m = Machine(
        "Weights",
        {"initial": {"02": 91, "0": 2, "-1": 1, "1048576": 3}},
        {"weights": state_field(T.map(), constant("initial"))},
        {
            "step": Command(
                {},
                (
                    put("weights", "2", values.indexed_get(key(2), -5) + 1),
                    put("weights", "0", 99),
                    put("weights", "0", values.indexed_get(key(0), -5) + 1),
                ),
            )
        },
        {
            "all": values,
            "scores": [values.indexed_get(key(n), -5) for n in (-1, 0, 1, 2, 1048576)],
            "different": values.indexed_get(key(1), 7),
        },
    )
    plan = Simulation({"m": m}, [Call("m", "step")], 2, history=True)
    expected = plan.run().rows
    assert expected["runs"][0]["m.scores"] == [1, 4, -5, -3, 3]
    binary = plan.compile(optimize=True).build()
    assert json.loads(subprocess.check_output([binary, "--require-typed"])) == expected


@rust
def test_list_updates_share_snapshot_even_on_key_collision():
    from edsl.sharedstate import choose, put, when

    def values(key):
        return field("groups").indexed_get(key, [])

    initial = {"a": ["x", "x", "y"], "b": ["z"]}
    key = arg("key")
    m = Machine(
        "Groups",
        {"initial": initial},
        {"groups": state_field(T.map(), constant("initial"))},
        {
            "move": Command(
                {"key": T.text()},
                (
                    put("groups", "a", values("a").removed("x")),
                    when(
                        key != "skip",
                        put(
                            "groups",
                            key,
                            choose(
                                key == "a",
                                values(key).appended("r").appended("s"),
                                values(key).appended("t"),
                            ),
                        ),
                    ),
                ),
            )
        },
        {"groups": field("groups")},
    )
    for keys in [("a",), ("b", "c", "skip")]:
        plan = Simulation({"m": m}, [Call("m", "move", {"key": k}) for k in keys], 1)
        expected = plan.run().rows
        if keys == ("a",):
            assert expected["runs"][0]["m.groups"]["a"] == ["x", "x", "y", "r", "s"]
        binary = plan.compile(optimize=True).build()
        assert (
            json.loads(subprocess.check_output([binary, "--require-typed"])) == expected
        )


def prefix_plan():
    """A list may remain empty across commands before its first assignment."""
    machine = Machine(
        "Select",
        {"items": [3, 2, 1]},
        {"prefix": state_field(T.sequence(T.integer()), [])},
        {
            "wait": Command({}, ()),
            "select": Command(
                {"n": T.integer()},
                (assign("prefix", constant("items").taken(arg("n"))),),
            ),
        },
        {"prefix": field("prefix"), "source": constant("items")},
    )
    return Simulation(
        {"m": machine},
        [Call("m", "wait"), Call("m", "select", {"n": Param("n")})],
        1,
        parameters={"n": 1},
        record={"prefix": View("m", "prefix"), "source": View("m", "source")},
    )


@rust
def test_taken_dynamic_prefix_boundaries():
    c = prefix_plan().grid(n=[0, 2, 5]).compile(optimize=True)
    assert c.is_typed
    rows = json.loads(subprocess.check_output([c.build(), "--require-typed"]))["runs"]
    assert [r["prefix"] for r in rows] == [[], [3, 2], [3, 2, 1]]
    assert all(r["source"] == [3, 2, 1] for r in rows)


@rust
def test_negative_take_does_not_wrap():
    c = prefix_plan().grid(n=[-1]).compile(optimize=True)
    assert c.is_typed
    result = subprocess.run([c.build(), "--require-typed"], capture_output=True)
    assert result.returncode != 0
    assert b"Plan requires the general scheduler" in result.stderr
