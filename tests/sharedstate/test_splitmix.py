"""Fixed portable simulation draws and input-order-sensitive shuffling."""

import json
import os
import subprocess

import pytest

from edsl.sharedstate import (
    Call,
    Command,
    Machine,
    Runtime,
    Simulation,
    splitmix_integer,
    splitmix_shuffle,
)
from edsl.sharedstate.dsl_runtime import DSLValidationError


def samples():
    return {
        "integer": splitmix_integer("0", -5, 255, scope="worker", key="1:2:3"),
        "wide": splitmix_integer("abc", -(2**63), 2**63 - 1, scope="测试", key="k"),
        "sequence": splitmix_shuffle(
            [1, 1, 2, 3, 4, 5], seed="42", scope="test", key="foo"
        ),
    }


def test_splitmix_vectors_and_native_parity():
    runtime = Runtime()
    expressions = samples()
    expected = {
        "integer": 100,
        "wide": -4680813438340521238,
        "sequence": [1, 3, 4, 5, 1, 2],
    }
    assert {k: runtime.evaluate(v, {}) for k, v in expressions.items()} == expected
    machine = Machine("Sampler", {}, {}, {"tick": Command({}, ())}, expressions)
    plan = Simulation({"m": machine}, [Call("m", "tick")], 1)
    rows = Simulation.from_json(plan.to_json()).run().rows
    assert plan.compile(optimize=True).is_typed
    if os.getenv("EDSL_TEST_RUST") == "1":
        assert plan.run(backend="rust").rows == rows
        binary = plan.compile(optimize=True).build()
        assert json.loads(subprocess.check_output([binary, "--require-typed"])) == rows


@pytest.mark.parametrize(
    "low, high", [(2, 2), (5, 1), (True, 3), (-(2**63) - 1, 1), (0, 2**63)]
)
def test_invalid_bounds(low, high):
    with pytest.raises(DSLValidationError):
        Runtime().evaluate(
            splitmix_integer("0", low, high, scope="sample", key="a"), {}
        )


def test_shuffle_keeps_input_and_requires_nonempty_key():
    items = [1, 1, 2, 3, 4, 5]
    shuffle = splitmix_shuffle(items, seed="42", scope="test", key="foo")
    assert Runtime().evaluate(shuffle, {}) == [1, 3, 4, 5, 1, 2]
    assert items == [1, 1, 2, 3, 4, 5]
    with pytest.raises(DSLValidationError):
        Runtime().evaluate(splitmix_shuffle(items, seed="42", scope="test", key=""), {})
