"""Regression checks for the Mesa ports and the reusable roster schedule."""

import json
import math
import os
import subprocess
from dataclasses import replace

import pytest

from edsl.sharedstate import (
    Command,
    Machine,
    Parallel,
    Param,
    Runtime,
    Simulation,
    Sweep,
    View,
    append,
    arg,
    assign,
    constant,
    expr,
    field,
    state_field,
)
from edsl.sharedstate import (
    StateType as T,
)
from edsl.sharedstate.dsl_runtime import DSLValidationError
from examples.mesa_models import MODELS
from examples.mesa_models.reference import CHECKS

SMALL = {
    "conways_game_of_life": dict(width=6, height=5),
    "virus_on_network": dict(num_nodes=12),
    "schelling": dict(width=4, height=5),
    "boltzmann_wealth_model": dict(n=10, width=3, height=4),
    "boid_flockers": dict(population_size=6, width=8, height=8, vision=5),
    "sugarscape_g1mt": dict(
        initial_population=5, landscape=[[0, 1, 2], [3, 2, 1], [2, 3, 3]], vision_max=2
    ),
    "pd_grid": dict(width=3, height=4),
    "epstein_civil_violence": dict(
        width=4,
        height=4,
        legitimacy=0.3,
        cop_density=0.2,
        cop_vision=2,
        citizen_vision=2,
    ),
    "wolf_sheep": dict(width=3, height=4, initial_sheep=6, initial_wolves=3),
    "alliance_formation": dict(n=8),
    "tram_model": dict(n_stations=3, station_spacing=20.0, dt=5.0),
}


def compare(a, b):
    if isinstance(a, dict):
        assert a.keys() == b.keys()
        for k, v in a.items():
            compare(v, b[k])
    elif isinstance(a, list):
        assert isinstance(b, list) and len(a) == len(b)
        for v, w in zip(a, b):
            compare(v, w)
    elif isinstance(a, float):
        assert math.isclose(a, b, abs_tol=1e-10, rel_tol=1e-10)
    else:
        assert a == b


def run(plan, *, require_typed=False):
    restored = Simulation.from_json(plan.to_json())
    assert plan.to_dict() == restored.to_dict()
    rows = restored.run().rows
    assert not any(r["rejections"] for r in rows["runs"])
    optimized = restored.compile(optimize=True)
    if require_typed:
        assert optimized.is_typed
    if os.getenv("EDSL_TEST_RUST") == "1":
        compare(rows, restored.run(backend="rust").rows)
        if optimized.is_typed:
            result = subprocess.check_output([optimized.build(), "--require-typed"])
            compare(rows, json.loads(result))
            assert optimized.run(columns=True).to_results().rows == json.loads(result)
    return rows


@pytest.mark.parametrize("model", sorted(SMALL))
def test_compiled_mesa(model):
    assert MODELS.keys() == SMALL.keys() == CHECKS.keys()
    rows = run(MODELS[model](**SMALL[model], rounds=3, seed=17), require_typed=True)
    assert rows["rounds"][0]["round"] == 0
    for row in rows["rounds"]:
        if model == "conways_game_of_life":
            assert set(row["alive"]) <= {0, 1}
        if model == "virus_on_network":
            assert set(row["state"]) <= {0, 1, 2}
        if model == "schelling":
            assert sorted(row["board"].values()) == sorted(
                rows["rounds"][0]["board"].values()
            )
            assert len(set(row["address"].values())) == len(row["address"])
        if model == "boltzmann_wealth_model":
            assert (
                sum(row["wealth"].values()) == 10 and min(row["wealth"].values()) >= 0
            )
            assert 0 <= row["gini"] <= 1
        if model == "boid_flockers":
            for bird in row["flock"].values():
                assert math.isclose(math.hypot(bird["dx"], bird["dy"]), 1.0)
                assert 0 <= bird["x"] < 8 and 0 <= bird["y"] < 8
        if model == "pd_grid":
            assert set(row["move"]) <= {"C", "D"}
        if model == "epstein_civil_violence":
            assert len(set(row["position"].values())) == len(row["status"])
            assert sum(row[k] for k in ("active", "quiet", "arrested")) == len(
                row["jail"]
            )
        if model == "alliance_formation":
            assert row["count"] == len(row["groups"]) + 8
            for group in row["groups"].values():
                assert all(
                    row["agents"][i]["level"] + 1 == row["agents"][group["id"]]["level"]
                    for i in group["members"]
                )
        if model == "wolf_sheep":
            assert sorted(row["wolves"] + row["sheep"]) == sorted(row["animals"])
        if model == "sugarscape_g1mt":
            assert row["count"] == len(
                {(v["x"], v["y"]) for v in row["traders"].values()}
            )
            assert all(min(v["sugar"], v["spice"]) > 0 for v in row["traders"].values())
        if model == "tram_model":
            assert 0 <= row["position"] <= 40 and 0 <= row["speed"] <= 15


def test_sweep_order_and_live_reads():
    fields = {
        "ids": state_field(T.sequence(), constant("roster")),
        "visits": state_field(T.sequence(), []),
    }
    inputs = {"id": T.text(), "size": T.integer()}
    m = Machine(
        "Roster",
        {"roster": ["a", "b"]},
        fields,
        {
            "grow": Command(inputs, (append("ids", arg("id") + "+"),)),
            "visit": Command(inputs, (append("visits", [arg("id"), arg("size")]),)),
        },
        dict(ids=field("ids"), size=field("ids").length(), visits=field("visits")),
    )
    step = Sweep(
        "ledger",
        ["grow", "visit"],
        View("ledger", "ids"),
        inputs={"size": View("ledger", "size")},
    )
    plan = Simulation({"ledger": m}, [step], 2, trace=True)
    result = run(plan)
    assert result["rounds"][1]["ledger.visits"] == [["a", 3], ["b", 4]]
    assert result["runs"][0]["ledger.visits"][-2:] == [["a+", 7], ["b+", 8]]
    assert len(result["events"]) == 12
    for invalid in [
        Parallel([step]),
        replace(step, command=[]),
        replace(step, item="size"),
        replace(step, command="missing"),
    ]:
        with pytest.raises(ValueError):
            replace(plan, schedule=[invalid])
    none = replace(
        plan,
        schedule=[replace(step, items=Param("pending"))],
        parameters={"pending": []},
    )
    assert none.run().rows["events"] == []
    with pytest.raises(ValueError, match="sequence"):
        none.run(parameters={"pending": True})


def test_indexed_data_is_not_executable_or_mutated():
    record = {"op": "unknown", "args": [1, 2], "kwargs": {}}
    m = Machine(
        "Table",
        {"rows": {"a": record}},
        {"data": state_field(T.map(), constant("rows"))},
        {"drop": Command({}, (assign("data", field("data").without_key("a")),))},
        {"first": field("data").indexed_get("a", "gone")},
    )
    loaded = Machine.from_json(m.to_json())
    with loaded.session() as session:
        assert session.render_view()["first"] == record
        session.execute("drop", {})
        assert session.render_view()["first"] == "gone"
    assert loaded.constants == m.constants
    with pytest.raises(ValueError, match="direct map reference"):
        replace(
            m, view={"bad": field("data").without_key("a").indexed_get("x")}
        ).validate()


@pytest.mark.parametrize(
    "op,args",
    [
        ("sqrt", [-1]),
        ("power", [-1, 0.5]),
        ("log", [0]),
        ("sin", [True]),
        ("floor", [2**63]),
        ("cos", []),
        ("atan2", [2]),
    ],
)
def test_invalid_real_functions(op, args):
    with pytest.raises(DSLValidationError):
        Runtime().evaluate(expr(op, *args), {})


def test_staged_infection_and_recovery():
    p = MODELS["virus_on_network"](
        num_nodes=3, edges=[(0, 1), (1, 2)], infected=[0], rounds=1
    )
    result = run(p.grid(spread=[0, 1], recovery=[1], check=[1], resistance=[1]))
    assert [r["state"] for r in result["runs"]] == [[2, 0, 0], [2, 2, 0]]


def test_sugar_trade_switch():
    people = [
        dict(x=i, y=0, sugar=s, spice=p, ms=1, mp=1, vision=1)
        for i, (s, p) in enumerate([(10, 40), (40, 10)])
    ]
    plan = MODELS["sugarscape_g1mt"](initial=people, landscape=[[0], [0]], rounds=1)
    off, on = run(plan.grid(enable_trade=[False, True]))["runs"]
    assert off["volume"] == 0 and on["volume"] == 15 and on["price"] == 1
    for k in ("sugar", "spice"):
        assert sum(a[k] for a in on["traders"].values()) == 48


def test_births_wait_for_next_species_sweep():
    p = MODELS["wolf_sheep"](
        initial_sheep=3, initial_wolves=0, sheep_reproduce=1.0, grass=False, rounds=2
    )
    rows = run(p)["rounds"]
    assert [len(r["sheep"]) for r in rows] == [3, 6, 12]
    for r in rows:
        assert math.isclose(
            sum(v["energy"] for v in r["animals"].values()),
            sum(v["energy"] for v in rows[0]["animals"].values()),
        )
