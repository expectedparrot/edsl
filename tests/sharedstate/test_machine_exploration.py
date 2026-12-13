from dataclasses import replace

import pytest

from edsl.sharedstate import (
    Command,
    Machine,
    StateType,
    arg,
    assign,
    current_value,
    field,
    put,
    state_field,
)
from edsl.sharedstate.exploration import explore_machine
from edsl.sharedstate.lifecycle import lifecycle_diagram


def gate():
    return Machine(
        name="gate",
        constants={},
        fields={"open": state_field(StateType.boolean(), False)},
        commands={"open": Command({}, (assign("open", True),), require=field("open"))},
        complete_when=field("open"),
        view={"closed": ~field("open")},
    )


def test_stuck_gate_is_valid_but_completion_is_unreachable():
    report = explore_machine(
        gate(), [{"command": "open"}], max_depth=0, max_states=1, max_transitions=1
    )
    assert report["coverage"] == "exhausted"
    assert report["findings"] == [{"kind": "stuck", "state": 0, "trace": []}]
    assert not report["completion_reached"]
    assert report["edges"] == [{"source": 0, "target": 0, "case": 0, "status": "noop"}]


def test_reachable_invariant_violation_has_shortest_replay_including_context():
    machine = replace(
        gate(),
        commands={
            "open": Command({}, (assign("open", current_value("allow", False)),))
        },
    )
    calls = [{"command": "open"}, {"command": "open", "current": {"allow": True}}]
    report = explore_machine(machine, calls, invariant="closed")
    assert report["coverage"] == "exhausted"
    assert report["findings"] == [
        {"kind": "invariant_violation", "state": 1, "trace": calls[1:]}
    ]
    assert report["completion_reached"]
    assert len(report["edges"]) == 4


@pytest.mark.parametrize(
    ("limits", "retained"),
    [
        ({"max_depth": 0}, 1),
        ({"max_states": 1}, 1),
        ({"max_transitions": 1}, 2),
    ],
)
def test_truncation_never_reports_a_false_stuck_state(limits, retained):
    machine = replace(
        gate(), commands={"toggle": Command({}, (assign("open", ~field("open")),))}
    )
    report = explore_machine(machine, [{"command": "toggle"}], **limits)
    assert report["limits_hit"] == list(limits)
    assert report["coverage"] == "truncated"
    assert not report["findings"]
    assert len(report["states"]) == retained
    assert "Partial exploration" in lifecycle_diagram(report)


def test_order_sensitive_states_and_entity_projection():
    machine = Machine(
        name="ordered",
        constants={},
        fields={"items": state_field(StateType.map(), {})},
        commands={
            "add": Command(
                {"key": StateType.text()}, (put("items", arg("key"), arg("key")),)
            )
        },
        view={"first": field("items").values().first()},
    )
    cases = [{"command": "add", "inputs": {"key": k}} for k in ("a", "b")]
    report = explore_machine(machine, cases)
    assert len(report["states"]) == 5  # {}, a, b, ab, ba
    diagram = lifecycle_diagram(report, project=["/items/a"])
    assert diagram.count('    state "') == 2
    assert "Exhaustive for supplied cases" in diagram
    assert "(missing)" in diagram


def test_invalid_view_on_dynamic_value_keeps_trace():
    machine = replace(
        gate(),
        fields={"text": state_field(StateType.any(), "initial")},
        commands={"change": Command({}, (assign("text", 1),))},
        complete_when=True,
        view={"label": field("text").stripped()},
    )
    calls = [{"command": "change"}]
    report = explore_machine(machine, calls)
    assert report["coverage"] == "execution_error"
    assert report["findings"][0]["trace"] == calls


def test_execution_error_has_input_witness():
    machine = replace(
        gate(),
        commands={
            "run": Command(
                {"n": StateType.integer()}, (assign("open", arg("n") / 0 == 1),)
            )
        },
    )
    calls = [{"command": "run", "inputs": {"n": 1}}]
    report = explore_machine(machine, calls)
    assert report["coverage"] == "execution_error"
    assert [finding["kind"] for finding in report["findings"]] == ["execution_error"]
    assert report["findings"][0]["trace"] == calls


def test_invariant_evaluation_error_keeps_trace_to_later_state():
    from edsl.sharedstate import choose

    machine = replace(
        gate(),
        fields={"n": state_field(StateType.integer(), 1)},
        commands={"zero": Command({}, (assign("n", 0),))},
        complete_when=True,
        view={"valid": choose(field("n") == 1, True, field("n") / field("n") == 1)},
    )
    calls = [{"command": "zero"}]
    report = explore_machine(machine, calls, invariant="valid")
    assert report["coverage"] == "execution_error"
    assert report["findings"][0]["operation"] == "invariant"
    assert report["findings"][0]["trace"] == calls


def test_parallel_edges_keep_both_labels_on_one_mermaid_arrow():
    machine = replace(
        gate(), commands={name: Command({}, ()) for name in ("left", "right")}
    )
    calls = [{"command": name} for name in machine.commands]
    diagram = lifecycle_diagram(explore_machine(machine, calls))
    assert diagram.count("S0 --> S0") == 1
    assert "left (noop)<br/>right (noop)" in diagram
