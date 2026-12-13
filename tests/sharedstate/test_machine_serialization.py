"""Direct field serialization preserves wire data without aliasing live definitions."""

from dataclasses import asdict

from edsl.sharedstate import (
    Machine,
    Command,
    StateType,
    state_field,
    field,
    assign,
    arg,
)
from edsl.sharedstate.dsl import encode


def test_direct_encoding_matches_original_wire_format_and_is_detached():
    machine = Machine(
        "Serialization",
        constants={"nested": {"choices": [1, 2]}},
        fields={"total": state_field(StateType.number(), 0)},
        commands={
            "add": Command(
                {"amount": StateType.number()},
                (assign("total", field("total") + arg("amount")),),
            )
        },
        view={"total": field("total")},
    )
    # Optional attachment checks are omitted when empty.
    original = asdict(machine)
    assert original.pop("checks") == ()
    expected = {"version": 1, **encode(original)}
    encoded = machine.to_dict()
    assert encoded == expected
    assert Machine.from_dict(encoded).to_dict() == expected
    encoded["constants"]["nested"]["choices"].append(3)
    encoded["commands"]["add"]["effects"][0]["args"][0]["args"].clear()
    assert machine.to_dict() == expected
    # Mutations of nested native data must still be reflected, never hidden by
    # an identity-based serialization cache.
    machine.constants["nested"]["choices"].append(4)
    assert machine.to_dict()["constants"]["nested"]["choices"] == [1, 2, 4]
