"""Serialized arrays concatenate regardless of frozen constant representation."""

import pytest

from edsl.sharedstate import Machine, constant
from edsl.sharedstate.dsl import Expr
from edsl.sharedstate.dsl_runtime import Runtime
from edsl.sharedstate.resources import ExecutionLimits, ResourceLimitError


@pytest.mark.parametrize("left_constant", [False, True])
@pytest.mark.parametrize("right_constant", [False, True])
def test_array_concatenation_round_trips_without_mutating_constants(
    left_constant, right_constant
):
    left = constant("left") if left_constant else [1, 2]
    right = constant("right") if right_constant else [3]
    machine = Machine(
        name="Concatenate",
        constants={"left": [1, 2], "right": [3]},
        fields={},
        commands={},
        view={"joined": Expr("add", (left, right))},
    )
    saved = machine.to_json()
    transported = Machine.from_json(saved)
    transported.validate()
    assert Runtime().render_view(transported, {}) == {"joined": [1, 2, 3]}
    assert transported.to_json() == saved


def test_mixed_array_concatenation_obeys_collection_limit():
    machine = Machine(
        name="Bounded concatenate",
        constants={"left": [1, 2]},
        fields={},
        commands={},
        view={"joined": constant("left") + [3, 4]},
    )
    with pytest.raises(ResourceLimitError, match="max_collection_items"):
        Runtime(limits=ExecutionLimits(max_collection_items=3)).render_view(machine, {})
