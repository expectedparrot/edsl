"""Initial state is a dependency graph, not JSON dictionary iteration order."""

import json

import pytest

from edsl.sharedstate import Machine, StateType, field, state_field
from edsl.sharedstate.dsl_runtime import Runtime


def test_initial_values_survive_canonical_json_key_order():
    machine = Machine(
        "initial dependencies",
        constants={},
        fields={
            "z_base": state_field(StateType.integer(), 4),
            "m_double": state_field(StateType.integer(), field("z_base") * 2),
            "a_total": state_field(
                StateType.integer(), field("m_double") + field("z_base")
            ),
        },
        commands={},
        view={"value": field("a_total")},
    )
    reopened = Machine.from_dict(
        json.loads(json.dumps(machine.to_dict(), sort_keys=True))
    )
    assert (
        Runtime().initial_state(reopened)
        == Runtime().initial_state(machine)
        == {
            "z_base": 4,
            "m_double": 8,
            "a_total": 12,
        }
    )


def test_forward_initial_reference_is_valid():
    machine = Machine(
        "forward initial",
        constants={},
        fields={
            "derived": state_field(StateType.integer(), field("base") + 1),
            "base": state_field(StateType.integer(), 10),
        },
        commands={},
        view={},
    )
    assert Runtime().initial_state(machine) == {"base": 10, "derived": 11}


@pytest.mark.parametrize(
    "fields",
    [
        {"self": state_field(StateType.integer(), field("self") + 1)},
        {
            "one": state_field(StateType.integer(), field("two")),
            "two": state_field(StateType.integer(), field("one")),
        },
    ],
)
def test_initial_reference_cycles_fail_with_a_diagnostic(fields):
    machine = Machine(
        "cyclic initial", constants={}, fields=fields, commands={}, view={}
    )
    with pytest.raises(ValueError, match="[Cc]yclic initial field"):
        machine.validate()
    with pytest.raises(ValueError, match="[Cc]yclic initial field"):
        Runtime().initial_state(machine)


def test_dotted_initial_reference_depends_on_its_root_field():
    machine = Machine(
        "nested initial",
        constants={},
        fields={
            "first": state_field(StateType.integer(), field("record.count") + 1),
            "record": state_field(
                StateType.record({"count": StateType.integer()}), {"count": 5}
            ),
        },
        commands={},
        view={},
    )
    machine.validate()
    assert Runtime().initial_state(machine)["first"] == 6
