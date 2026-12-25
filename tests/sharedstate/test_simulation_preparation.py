"""Per-run preparation must preserve the ordinary interpreter's semantics."""

from dataclasses import replace

import pytest

from edsl.sharedstate import (
    Command,
    Each,
    ExecutionLimits,
    Machine,
    MachineValidationError,
    Param,
    Population,
    ResourceLimitError,
    Runtime,
    Simulation,
    StateType,
    UnsupportedCapabilityError,
    Views,
    append,
    arg,
    constant,
    current_value,
    field,
    state_field,
)
from edsl.sharedstate.simulation import runner


def counter():
    return Machine(
        name="Counter",
        constants={"step": 1},
        fields={"items": state_field(StateType.sequence(StateType.integer()), [])},
        commands={
            "tick": Command(
                {"n": StateType.integer()},
                (append("items", arg("n") + constant("step")),),
            )
        },
        view={"items": field("items"), "index": current_value("index", -1)},
    )


def plan_for(machine):
    return (
        Simulation(
            machines={"c": Population(machine, n=2)},
            schedule=[Each("c", "tick", {"n": Param("n")})],
            max_rounds=2,
            parameters={"n": 0},
            record={"items": Views("c", "items"), "indices": Views("c", "index")},
        )
        .grid(n=[1, 2])
        .replicate(3)
    )


def test_snapshot_is_checked_once_per_run_and_does_not_share_state(monkeypatch):
    machine = counter()
    plan = plan_for(machine)
    checked = []
    check = Machine.check_capabilities

    def count(self, manifest):
        checked.append(self)
        return check(self, manifest)

    monkeypatch.setattr(Machine, "check_capabilities", count)
    rows = plan.run().rows["runs"]
    assert len(checked) == 1 and checked[0] is not machine
    assert [row["items"] for row in rows] == [[[2, 2], [2, 2]]] * 3 + [
        [[3, 3], [3, 3]]
    ] * 3
    assert all(row["indices"] == [0, 1] for row in rows)
    rows[0]["items"][0].append(99)
    assert rows[0]["items"][1] == rows[1]["items"][0] == [2, 2]

    machine.constants["step"] = 5
    assert plan.run().rows["runs"][0]["items"] == [[6, 6], [6, 6]]
    assert len(checked) == 2 and checked[1] is not checked[0]
    machine.view["bad"] = field("missing")
    with pytest.raises(MachineValidationError):
        plan.run()


def test_preparation_still_fails_for_unsupported_machines(monkeypatch):
    supported = set(Runtime().capability_manifest()["supported"])
    limited = Runtime(capabilities=supported - {"effect:append@1"})
    monkeypatch.setattr(runner, "default_runtime", lambda: limited)
    with pytest.raises(UnsupportedCapabilityError, match="effect:append"):
        plan_for(counter()).run()


def test_callback_validators_still_run_for_every_operation():
    runtime = Runtime()
    calls = []
    runtime.register("custom", 1, lambda *a: None, validate_constants=calls.append)
    machine = replace(counter(), algorithms=("custom@1",))
    spec, initial = runtime._prepare_simulation(machine)
    assert spec is machine and initial is None
    state = runtime.initial_state(spec)
    runtime.render_view(spec, state)
    assert calls == [spec.constants, spec.constants]


def test_prepared_and_ordinary_operations_have_the_same_step_threshold():
    machine = counter()

    def run(steps, prepared):
        runtime = Runtime(limits=ExecutionLimits(max_steps=steps))
        if prepared:
            spec, state = runtime._prepare_simulation(machine)
        else:
            spec, state = machine, runtime.initial_state(machine)
        for n in range(4):
            state = runtime.execute(spec, state, "tick", {"n": n}).state
            assert runtime.render_view(spec, state)["items"] == state["items"]
        return state

    low, high = 1, 10000
    while low < high:
        mid = (low + high) // 2
        try:
            run(mid, False)
        except ResourceLimitError:
            low = mid + 1
        else:
            high = mid
    for prepared in (False, True):
        assert run(low, prepared) == {"items": [1, 2, 3, 4]}
        with pytest.raises(ResourceLimitError, match="max_steps"):
            run(low - 1, prepared)


def test_reference_reads_keep_live_inputs_and_computed_defaults():
    runtime = Runtime()
    amount = current_value("override", arg("n") + constant("step"))
    machine = replace(
        counter(),
        commands={
            "tick": Command({"n": StateType.integer()}, (append("items", amount),))
        },
    )
    spec, state = runtime._prepare_simulation(machine)
    for i, current in enumerate(({}, {"override": 8}, {})):
        state = runtime.execute(spec, state, "tick", {"n": i}, current=current).state
    assert state["items"] == [1, 8, 3]
