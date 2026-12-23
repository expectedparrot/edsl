"""Explore a machine with a finite alphabet of concrete command calls."""

from __future__ import annotations

import json
from dataclasses import replace

from edsl._data_contracts import validate_data

from .dsl import Machine
from .dsl_runtime import Runtime
from .exceptions import StateCheckError, UnsupportedCapabilityError

_EVALUATION_ERRORS = (ArithmeticError, AttributeError, LookupError, TypeError, ValueError)
_DEFAULT_LIMITS = {"max_depth": 12, "max_states": 100, "max_transitions": 1000}
# Opening a package can trigger several checks without an explicit explore call.
_AUTOMATIC_TRANSITION_BUDGET = 10_000


def verify_declared_checks(machine, location, *, require_completion=False):
    """Gate attachment or scheduling on the author's finite command domains."""
    if not machine.checks:
        return
    machine.validate()
    checks = [
        (f"{machine.name}.checks[{i}]", check) for i, check in enumerate(machine.checks)
    ]
    if checks and require_completion:
        if len(checks) == 1:
            name, check = checks[0]
            checks = [(name, {**check, "check_completion": True})]
        else:
            # A safety check may exercise only one phase of a study. A finishing
            # path can use calls from several phases.
            calls = {
                state_key(call): call for _, check in checks for call in check["cases"]
            }
            options = {"cases": list(calls.values()), "check_completion": True}
            for key, default in _DEFAULT_LIMITS.items():
                options[key] = max(check.get(key, default) for _, check in checks)
            checks.append((f"{machine.name} completion", options))
    remaining = _AUTOMATIC_TRANSITION_BUDGET
    for name, options in checks:
        label = f"{location}, {name}"
        requested = options.get("max_transitions", _DEFAULT_LIMITS["max_transitions"])
        if options["cases"] and remaining == 0:
            raise StateCheckError(
                label, "inconclusive", "automatic transition budget exhausted"
            )
        options = {**options, "max_transitions": min(requested, max(remaining, 1))}
        try:
            # The declarations are authoring metadata, not command inputs.
            report = explore_machine(replace(machine, checks=()), **options)
        except UnsupportedCapabilityError as exc:
            raise StateCheckError(label, "inconclusive", str(exc)) from exc
        except _EVALUATION_ERRORS as exc:
            raise StateCheckError(label, "invalid", str(exc)) from exc
        remaining -= report["attempted"]

        # A waiting state is permitted unless a required property is violated.
        violations = [f for f in report["findings"] if f["kind"] != "stuck"]
        if violations:
            first = min(violations, key=lambda f: len(f["trace"]))
            reason = first["kind"]
            if reason == "invariant_violation":
                reason += f" in view {options['invariant']!r}"
            if "message" in first:
                reason += f": {first['message']}"
            raise StateCheckError(label, "failed", reason, trace=first["trace"])
        if report["coverage"] != "exhausted":
            limits = str(report["limits_hit"])
            if "max_transitions" in report["limits_hit"] and remaining == 0:
                limits += f" (automatic budget {_AUTOMATIC_TRANSITION_BUDGET})"
            raise StateCheckError(
                label, "inconclusive", f"search limits reached: {limits}"
            )


def state_key(state):
    # values() exposes map insertion order. Sorting keys here can hide successors.
    return json.dumps(state, separators=(",", ":"), allow_nan=False)


def validate_call(case):
    """Validate the shared replay/exploration syntax and distinguish explicit close."""
    if not isinstance(case, dict):
        raise ValueError("Expected a call object")
    if not isinstance(case.get("inputs", {}), dict):
        raise ValueError("Call inputs must be an object")
    if "operation" in case:
        if case["operation"] != "close" or "command" in case or case.get("inputs"):
            raise ValueError(
                "An explicit close uses operation='close' with no command or inputs"
            )
    elif not isinstance(case.get("command"), str):
        raise ValueError("Expected a command name or operation='close'")


def execute_call(runtime, machine, state, case, *, closed):
    """Execute a fresh write, retaining the historical close flag used by reads."""
    if "operation" in case:
        result = runtime.close_result(machine, state)
        return result, closed or result.event["status"] != "rejected"
    result = runtime.execute(
        machine,
        state,
        case["command"],
        case.get("inputs", {}),
        current=case.get("current"),
    )
    return result, closed


def _states_without_completion(states, edges):
    """Reverse search from every goal in an exhaustively explored graph."""
    predecessors = [[] for _ in states]
    for edge in edges:
        predecessors[edge["target"]].append(edge["source"])
    pending = [i for i, node in enumerate(states) if node["complete"]]
    can_finish = set(pending)
    while pending:
        for previous in predecessors[pending.pop()]:
            if previous not in can_finish:
                can_finish.add(previous)
                pending.append(previous)
    return [i for i in range(len(states)) if i not in can_finish]


def explore_machine(
    machine: Machine,
    cases: list[dict],
    *,
    invariant: str | None = None,
    check_completion: bool = False,
    max_depth: int = _DEFAULT_LIMITS["max_depth"],
    max_states: int = _DEFAULT_LIMITS["max_states"],
    max_transitions: int = _DEFAULT_LIMITS["max_transitions"],
) -> dict:
    """Breadth-first search from initialization with the built-in runtime.

    A case supplies a command, inputs and optional current context. Each is
    available at every state, including states satisfying complete_when.
    An invariant names a Boolean machine view evaluated with empty context.
    Finding traces use the same format as ep state simulate.
    """
    for name, value, minimum in (
        ("max_depth", max_depth, 0),
        ("max_states", max_states, 1),
        ("max_transitions", max_transitions, 1),
    ):
        if type(value) is not int or value < minimum:
            raise ValueError(f"{name} must be an integer >= {minimum}")
    if not isinstance(cases, list):
        raise ValueError("cases must be a JSON array")
    if invariant is not None and invariant not in machine.view:
        raise ValueError(f"Unknown invariant view {invariant!r}")
    if check_completion and machine.complete_when is None:
        raise ValueError(
            "Checking completion paths requires a complete_when expression"
        )

    machine.validate()
    runtime = Runtime()
    initial = runtime.initial_state(machine)
    for index, case in enumerate(cases):
        validate_call(case)
        if set(case) - {"operation", "command", "inputs", "current"}:
            raise ValueError(f"Invalid command case at index {index}")
        if not isinstance(case.get("current", {}), dict):
            raise ValueError(f"Case {index} current must be an object")
        validate_data(case, path=f"cases[{index}]")
        if "operation" in case:
            continue
        command = case["command"]
        if command not in machine.commands:
            raise ValueError(f"Unknown command at case {index}: {command!r}")
        runtime._validate_inputs(
            machine.commands[command], case.get("inputs", {}), machine.constants
        )

    states = []
    parents = []
    ids = {}
    findings = []
    edges = []
    observed = set()
    limits_hit = set()
    attempted = 0
    completion_reached = False

    def trace(index):
        path = []
        while parents[index] is not None:
            index, case_index = parents[index]
            path.append(cases[case_index])
        return path[::-1]

    def discover(state, depth, parent, key, closed):
        nonlocal completion_reached
        index = len(states)
        ids[key] = index
        parents.append(parent)
        try:
            complete = runtime.complete(machine, state)
        except _EVALUATION_ERRORS as exc:
            findings.append(
                {
                    "kind": "execution_error",
                    "state": index,
                    "operation": "complete_when",
                    "message": str(exc),
                    "trace": trace(index),
                }
            )
            complete = None
        completion_reached |= complete is True
        states.append(
            {"state": state, "depth": depth, "complete": complete, "closed": closed}
        )
        if invariant is not None:
            context = {
                "state": state,
                "constant": machine.constants,
                "input": {},
                "current": {"closed": closed},
            }
            try:
                value = runtime.evaluate(machine.view[invariant], context)
            except _EVALUATION_ERRORS as exc:
                findings.append(
                    {
                        "kind": "execution_error",
                        "state": index,
                        "operation": "invariant",
                        "message": str(exc),
                        "trace": trace(index),
                    }
                )
                return index
            if type(value) is not bool:
                raise ValueError(f"Invariant view {invariant!r} must return a Boolean")
            if not value:
                findings.append(
                    {
                        "kind": "invariant_violation",
                        "state": index,
                        "trace": trace(index),
                    }
                )
        return index

    discover(initial, 0, None, (False, state_key(initial)), False)
    # Appending to this queue while iterating preserves BFS discovery order.
    for source, node in enumerate(states):
        changed = False
        all_calls_succeeded = True
        for case_index, case in enumerate(cases):
            if attempted == max_transitions:
                limits_hit.add("max_transitions")
                break
            attempted += 1
            try:
                result, closed = execute_call(
                    runtime,
                    machine,
                    node["state"],
                    case,
                    closed=node["closed"],
                )
            except _EVALUATION_ERRORS as exc:
                findings.append(
                    {
                        "kind": "execution_error",
                        "state": source,
                        "message": str(exc),
                        "trace": [*trace(source), case],
                    }
                )
                # An errored command cannot establish that this state is stuck.
                all_calls_succeeded = False
                continue
            key = (closed, state_key(result.state))
            target = ids.get(key)
            if target != source:
                changed = True
            if target is None:
                if node["depth"] >= max_depth:
                    limits_hit.add("max_depth")
                    continue
                if len(states) >= max_states:
                    limits_hit.add("max_states")
                    continue
                target = discover(
                    result.state, node["depth"] + 1, (source, case_index), key, closed
                )
            edges.append(
                {
                    "source": source,
                    "target": target,
                    "case": case_index,
                    "status": result.event["status"],
                }
            )
            # simulate renders the view with the caller's context after every
            # command, including rejected writes and no-ops at a known state.
            if machine.view:
                current = case.get("current", {})
                observation = (target, state_key(current))
                if observation not in observed:
                    observed.add(observation)
                    try:
                        runtime.render_view(
                            machine, result.state, current=current, closed=closed
                        )
                    except _EVALUATION_ERRORS as exc:
                        findings.append(
                            {
                                "kind": "execution_error",
                                "operation": "render_view",
                                "state": target,
                                "message": str(exc),
                                "trace": [*trace(source), case],
                            }
                        )
        else:
            if all_calls_succeeded and not changed and node["complete"] is False:
                findings.append(
                    {"kind": "stuck", "state": source, "trace": trace(source)}
                )
            continue
        break

    coverage = "truncated" if limits_hit else "exhausted"
    if any(finding["kind"] == "execution_error" for finding in findings):
        coverage = "execution_error"
    completion_check = "not_requested"
    if check_completion:
        completion_check = "inconclusive"
        if coverage == "exhausted":
            trapped = _states_without_completion(states, edges)
            completion_check = "failed" if trapped else "passed"
            if trapped:
                # Discovery order gives the shortest witness to any trapped state.
                first = trapped[0]
                findings.append(
                    {
                        "kind": "no_completion_path",
                        "state": first,
                        "trace": trace(first),
                        "states_without_path": trapped,
                    }
                )
    return {
        "machine": machine.name,
        "coverage": coverage,
        "limits_hit": sorted(limits_hit),
        "cases": cases,
        "attempted": attempted,
        "completion_reached": completion_reached,
        "completion_check": completion_check,
        "invariant": invariant,
        "states": states,
        "edges": edges,
        "findings": findings,
    }
