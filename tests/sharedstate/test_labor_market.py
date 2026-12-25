"""Worker beliefs, job selection, paired draws and typed execution."""

import json
import os
import subprocess

import pytest

from edsl.examples.shared_state.labor_market import (
    labor_market,
    observations,
    vacancy,
    worker,
)
from edsl.sharedstate import Runtime, Simulation


def test_dot_products_and_leave_own_application_out_of_beliefs():
    rt, machine = Runtime(), worker(3, 2)
    state = rt.execute(
        machine,
        rt.initial_state(machine),
        "prepare",
        {"skills": [1.0, 0.5], "tasks": [[0.0, 1.0], [1.0, 1.0], [0.5, 0.5]]},
    ).state
    assert state["outputs"] == [0.5, 1.5, 0.75]
    state["application"] = "1"
    assert rt.render_view(machine, state)["output"] == 1.5
    counts = {"counts": [0, 3, 1], "learning": 0.25}
    after = rt.execute(machine, state, "learn", counts).state
    assert after["rivals"] == [0.75, 1.25, 1.0]
    state["application"] = "skip"
    assert rt.execute(machine, state, "learn", counts).state["rivals"] == [
        0.75,
        1.5,
        1.0,
    ]


def test_jobs_choose_the_most_productive_applicant_and_can_stay_empty():
    rt, job = Runtime(), vacancy(4)
    inputs = {"applications": ["0", "skip", "0", "0"], "outputs": [1.0, 0.0, 2.0, 2.0]}
    filled = rt.execute(job, rt.initial_state(job), "hire", dict(inputs, id="0")).state
    assert (filled["count"], filled["hire"]) == (3, 2)
    empty = rt.execute(job, filled, "hire", dict(inputs, id="1")).state
    assert (empty["count"], empty["hire"]) == (0, -1)


def small_plan():
    return (
        labor_market(n=7, dimensions=3, rounds=4)
        .grid(learning=[0.0, 0.25], cost_scale=[1.0, 0.5])
        .replicate(2)
    )


def test_grid_balances_and_learning_only_affects_later_rounds():
    plan = Simulation.from_json(small_plan().to_json())
    results = plan.run()
    rows = list(observations(plan, results))
    assert len(rows) == 32
    assert all(0 <= r["hires"] <= r["applications"] <= 7 for r in rows)
    first = {}
    for r in results.rows["rounds"]:
        if r["round"] == 1:
            key = (r["seed"], r["param.cost_scale"])
            assert r["applications"] == first.setdefault(key, r["applications"])
    assert len(first) == 4


@pytest.mark.skipif(os.getenv("EDSL_TEST_RUST") != "1", reason="requires Rust")
def test_typed_labor_market_matches_python():
    plan = small_plan()
    compiled = plan.compile(optimize=True)
    assert compiled.is_typed
    rows = json.loads(subprocess.check_output([compiled.build(), "--require-typed"]))
    assert rows == plan.run().rows
