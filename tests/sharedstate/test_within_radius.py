"""Portable radius queries and the compiler's live spatial index."""

import json
import os
import subprocess
from dataclasses import replace

import pytest

from edsl.sharedstate import (
    Call,
    Command,
    Runtime,
    Simulation,
    field,
    put,
    within_radius,
)
from edsl.sharedstate.dsl_runtime import DSLValidationError
from examples.mesa_models.common import world


def nearby(table, radius, periodic=True):
    return within_radius(
        table,
        0,
        0,
        radius,
        width=10,
        height=20,
        periodic=periodic,
        x_field="east",
        y_field="north",
    )


def test_live_index_order_and_boundaries():
    rows = {
        "z": dict(east=9, north=0),
        "a": dict(east=0, north=0),
        "b": dict(east=3, north=4),
        "c": dict(east=0, north=19),
    }
    rows.update({str(i): dict(east=6, north=7) for i in range(130)})
    rows["last"] = dict(east=1, north=0)
    plan = world(
        "Sites",
        dict(sites=rows),
        {
            "move": Command(
                {},
                (
                    put("sites", "z", dict(east=6, north=8)),
                    put("sites", "b", dict(east=0, north=1)),
                    put("sites", "new", dict(east=0, north=0)),
                ),
            )
        },
        dict(
            wrapped=nearby(field("sites"), 1),
            bounded=nearby(field("sites"), 5, False),
            all_sites=nearby(field("sites"), 50),
            exact=nearby(field("sites"), 0),
        ),
        [Call("world", "move")],
        1,
        42,
    )
    plan = Simulation.from_json(plan.to_json())
    expected = plan.run(history=True).rows
    before, after = expected["rounds"]
    assert before["wrapped"] == [rows[k] for k in ("z", "a", "c", "last")]
    assert before["bounded"] == [rows[k] for k in ("a", "b", "last")]
    assert before["all_sites"] == list(rows.values())
    assert after["wrapped"] == [
        rows["a"],
        dict(east=0, north=1),
        rows["c"],
        rows["last"],
        rows["a"],
    ]
    assert after["exact"] == [rows["a"], rows["a"]]
    assert len(after["all_sites"]) == len(rows) + 1

    plan = replace(plan, history=True)
    compiled = plan.compile(optimize=True)
    assert compiled.is_typed
    if os.getenv("EDSL_TEST_RUST") == "1":
        assert plan.run(backend="rust").rows == expected
        output = subprocess.check_output([compiled.build(), "--require-typed"])
        assert json.loads(output) == expected


@pytest.mark.parametrize(
    "table,radius",
    [
        ({"i": dict(east=10, north=1)}, 1),
        ({"j": dict(east=-1, north=1)}, 0),
        ({"k": {}}, 4),
        ({}, -1),
        ({}, True),
    ],
)
def test_invalid_query(table, radius):
    with pytest.raises(DSLValidationError):
        Runtime().evaluate(nearby(table, radius), {})


def test_squared_distance_at_numeric_limits():
    for n in (1e-200, 1e200):
        table = {"a": {"x": n, "y": n}, "b": {"x": 0.0, "y": n}}
        query = within_radius(table, 0.0, 0.0, n, width=2 * n, height=2 * n)
        assert Runtime().evaluate(query, {}) == [table["b"]]
