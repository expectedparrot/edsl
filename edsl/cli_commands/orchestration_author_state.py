"""Bind CLI-built native machines to scoped experiment steps."""

import json
import click
from edsl.cli_shared import read_json_file
from edsl.sharedstate import (
    Machine,
    SharedState,
    SharedStateMap,
    StateRead,
    StateWrite,
    step_to_dict,
)
from edsl.sharedstate.refs import AnswerRef, ContextRef
from .orchestration_author import (
    edit,
    add,
    named,
    rehearsal_case,
    check_assigned,
    assigned_participants,
)


def state_map(data, name):
    return SharedStateMap.from_dict(named(data.get("states", []), name)["definition"])


def bound_operation(op):
    """Reference the draft's saved resource rather than repeat its full machine."""
    result = step_to_dict(op)
    result["definition"] = {"$state_definition": op.state_id}
    return result


def register_state_commands(author):
    @author.command("state")
    @click.option("--name", required=True, help="Stable state resource ID.")
    @click.option(
        "--machine",
        multiple=True,
        required=True,
        help="NAME=PATH to a machine built with ep state.",
    )
    @edit
    def state(data, name, machine):
        machines = {}
        for binding in machine:
            key, separator, path = binding.partition("=")
            if not separator or key in machines:
                raise ValueError("Use unique NAME=PATH machine bindings")
            machines[key] = Machine.from_dict(read_json_file(path))
        value = SharedStateMap(SharedState(**machines), state_id=name)
        add(
            data.setdefault("states", []), {"name": name, "definition": value.to_dict()}
        )

    @author.command("state-gate")
    @click.option("--step", required=True)
    @click.option("--state", required=True)
    @click.option("--machine", required=True)
    @click.option("--scope", required=True)
    @click.option("--when", required=True, type=click.Choice(["open", "complete"]))
    @edit
    def gate(data, step, state, machine, scope, when):
        """Gate new work on a machine being open or complete; combine with existing conditions."""
        from edsl.sharedstate import StateCondition
        from edsl.workflows.definition import (
            MachineCompleteCondition,
            NotCondition,
            AllCondition,
            condition_from_dict,
        )

        row = named(data["steps"], step)
        value = state_map(data, state)
        if machine not in value.definition.machines or not scope:
            raise ValueError("Use a known machine and nonempty scope")
        if value.definition.machines[machine].complete_when is None:
            raise ValueError(
                "Declare the machine's completion condition before binding it"
            )
        identity = {"state": state, "machine": machine, "scope": scope}
        gates = row.setdefault("state_gates", [])
        if identity in gates:
            raise ValueError("A gate for this state/machine/scope is already declared")
        condition = MachineCompleteCondition(
            StateCondition(state, value.definition, scope, machine)
        )
        if when == "open":
            condition = NotCondition(condition)
        if row.get("condition") is not None:
            condition = AllCondition((condition, condition_from_dict(row["condition"])))
        row["condition"] = condition.to_dict()
        gates.append(identity)

    @author.command("state-read")
    @click.option("--step", required=True)
    @click.option("--state", required=True)
    @click.option("--machine", required=True)
    @click.option("--scope", required=True, help="Literal scope, e.g. group-1.")
    @click.option(
        "--parameter",
        multiple=True,
        help='NAME=JSON literal available as current("view_parameters.NAME") in the machine view.',
    )
    @edit
    def read(data, step, state, machine, scope, parameter):
        row = named(data["steps"], step)
        value = state_map(data, state)
        if machine not in value.definition.machines or not scope:
            raise ValueError("Use a known machine and nonempty scope")
        reads = row.setdefault("reads", [])
        if any(
            op["state_id"] == state and op["target"] == machine and op["scope"] == scope
            for op in reads
        ):
            raise ValueError("Duplicate state read")
        parameters = {}
        for binding in parameter:
            key, separator, raw = binding.partition("=")
            if not separator or not key or "." in key or key in parameters:
                raise ValueError(
                    "Use unique nonempty NAME=JSON view parameters without dots"
                )
            parameters[key] = json.loads(raw)
        op = StateRead(
            state,
            value.definition,
            scope,
            machine,
            f"{step}-read-{len(reads)}",
            view_parameters=parameters,
        )
        reads.append(bound_operation(op))

    @author.command("state-write")
    @click.option("--step", required=True)
    @click.option("--state", required=True)
    @click.option("--machine", required=True)
    @click.option("--scope", required=True)
    @click.option("--command", required=True)
    @click.option(
        "--input-answer", multiple=True, help="INPUT=QUESTION from this step's answer."
    )
    @click.option(
        "--input-trait",
        multiple=True,
        help="INPUT=TRAIT from the responding participant.",
    )
    @click.option("--input-json", multiple=True, help="INPUT=JSON literal value.")
    @edit
    def write(
        data,
        step,
        state,
        machine,
        scope,
        command,
        input_answer,
        input_trait,
        input_json,
    ):
        row = named(data["steps"], step)
        value = state_map(data, state)
        if machine not in value.definition.machines or not scope:
            raise ValueError("Use a known machine and nonempty scope")
        target = value.definition.machines[machine]
        if command != "$close" and command not in target.commands:
            raise ValueError(f"Unknown machine command: {command}")
        inputs = {}
        for kind, bindings in [
            ("answer", input_answer),
            ("trait", input_trait),
            ("json", input_json),
        ]:
            for binding in bindings:
                key, separator, raw = binding.partition("=")
                if not separator or not key or key in inputs:
                    raise ValueError("Use unique INPUT=VALUE bindings")
                if kind == "answer":
                    if raw not in [
                        q["question_name"] for q in row["survey"]["questions"]
                    ]:
                        raise ValueError("Unknown answer question")
                    inputs[key] = AnswerRef(raw)
                elif kind == "trait":
                    selected = assigned_participants(data, row["assignee"])
                    if not raw or any(
                        raw not in {"role", "group", *p.get("traits", {})}
                        for p in selected
                    ):
                        raise ValueError(
                            "Trait must exist for every assigned participant"
                        )
                    inputs[key] = ContextRef(("agent", raw))
                else:
                    inputs[key] = json.loads(raw)
        expected = (
            set() if command == "$close" else set(target.commands[command].inputs)
        )
        if expected != set(inputs):
            raise ValueError(f"Command inputs mismatch: expected {sorted(expected)}")
        writes = row.setdefault("writes", [])
        op = StateWrite.create(
            state_id=state,
            definition=value.definition,
            scope=scope,
            target=machine,
            command=command,
            inputs=inputs,
            step_id=f"{step}-write-{len(writes)}",
        )
        writes.append(bound_operation(op))

    @author.command("case-state")
    @click.option("--case", required=True)
    @click.option("--state", required=True)
    @click.option("--scope", required=True)
    @click.option("--machine", required=True)
    @click.option(
        "--field", multiple=True, required=True, help="FIELD=JSON expected final value."
    )
    @edit
    def check(data, case, state, scope, machine, field):
        value = state_map(data, state)
        if machine not in value.definition.machines or not scope:
            raise ValueError("Use a known machine and nonempty scope")
        expected = {}
        for binding in field:
            key, separator, raw = binding.partition("=")
            if (
                not separator
                or key in expected
                or key not in value.definition.machines[machine].fields
            ):
                raise ValueError("Use unique known FIELD=JSON expectations")
            expected[key] = json.loads(raw)
        rehearsal_case(data, case).setdefault("expected_state", []).append(
            {"state_id": state, "scope": scope, "machines": {machine: expected}}
        )

    @author.command("case-view")
    @click.option("--case", required=True)
    @click.option("--step", required=True)
    @click.option("--participant", required=True)
    @click.option("--machine", required=True)
    @click.option(
        "--at",
        type=click.Choice(["opening", "submission"]),
        default="opening",
        show_default=True,
        help="Check the frozen opening view or the live observation recorded with the response.",
    )
    @click.option(
        "--equals",
        required=True,
        help="Exact JSON object exposed by this machine. Extra fields fail the check.",
    )
    @edit
    def check_view(data, case, step, participant, machine, at, equals):
        row = check_assigned(data, step, participant)
        if not any(read["target"] == machine for read in row.get("reads", [])):
            raise ValueError("The step must read the selected machine")
        if at == "submission" and machine not in row.get("metadata", {}).get(
            "live_observation", {}
        ).get("targets", []):
            raise ValueError(
                "Submission views require a live observation of this machine"
            )
        expected = json.loads(equals)
        if not isinstance(expected, dict):
            raise ValueError("The expected view must be a JSON object")
        check = dict(
            step=step, participant=participant, machine=machine, equals=expected
        )
        if at != "opening":
            check["at"] = at
        rehearsal_case(data, case).setdefault("expected_views", []).append(check)

    @author.command("case-event")
    @click.option("--case", required=True)
    @click.option("--step", required=True)
    @click.option("--participant", required=True)
    @click.option(
        "--write-index",
        default=0,
        type=click.IntRange(min=0),
        show_default=True,
        help="Zero-based state-write index within this step.",
    )
    @click.option(
        "--status",
        required=True,
        type=click.Choice(["applied", "noop", "rejected"]),
        help="Expected machine event, distinct from successful interview submission.",
    )
    @click.option(
        "--reason", help="Required rejection reason code for rejected events."
    )
    @edit
    def check_event(data, case, step, participant, write_index, status, reason):
        row = check_assigned(data, step, participant)
        if write_index >= len(row.get("writes", [])):
            raise ValueError("The step must have a state write at --write-index")
        if (status == "rejected") != bool(reason):
            raise ValueError("Use --reason exactly when --status is rejected")
        checks = rehearsal_case(data, case).setdefault("expected_events", [])
        if any(
            (check["step"], check["participant"], check["write_index"])
            == (step, participant, write_index)
            for check in checks
        ):
            raise ValueError("Duplicate state-event expectation")
        checks.append(
            dict(
                step=step,
                participant=participant,
                write_index=write_index,
                status=status,
                reason_code=reason,
            )
        )
