"""Read-only debugging of native state expressions against explicit data."""

import json
import click

from edsl._data_contracts import validate_data
from edsl.cli_shared import output, error, EXIT_VALIDATION
from edsl.sharedstate.expression_syntax import parse_expression
from edsl.sharedstate.dsl_runtime import Runtime


def register(state):
    @state.command("evaluate")
    @click.option(
        "--expression",
        required=True,
        help="Native state expression; never Python code.",
    )
    @click.option(
        "--file",
        "file_path",
        help="Optional Machine JSON providing constants and initial state.",
    )
    @click.option(
        "--inputs",
        default="{}",
        help="JSON input map for arg(...); no command is executed.",
    )
    @click.option("--current", default="{}", help="JSON current-participant context.")
    @click.option(
        "--state",
        "state_json",
        help="Complete JSON state snapshot; requires --file and matching field types.",
    )
    def evaluate(expression, file_path, inputs, current, state_json):
        """Evaluate one expression without changing a machine or running a transition."""
        from .state import _load_machine

        try:
            machine = _load_machine(file_path) if file_path else None
            runtime = Runtime()

            def mapping(raw, label):
                value = json.loads(raw)
                if not isinstance(value, dict):
                    raise ValueError(f"{label} must be a JSON object")
                validate_data(value, path=label)
                return value

            inputs = mapping(inputs, "inputs")
            current = mapping(current, "current")
            if state_json is not None and machine is None:
                raise ValueError("A supplied state snapshot requires --file")
            state = (
                mapping(state_json, "state")
                if state_json is not None
                else runtime.initial_state(machine) if machine is not None else {}
            )
            context = {
                "constant": machine.constants if machine is not None else {},
                "state": state,
                "input": inputs,
                "current": current,
            }
            if machine is not None:
                runtime.validate_capabilities(machine)
                if set(state) != set(machine.fields):
                    raise ValueError(
                        "State snapshot must contain exactly the machine fields"
                    )
                for name, field in machine.fields.items():
                    runtime._validate_type(name, state[name], field.type, context)
            parsed = parse_expression(expression)
            value = runtime.evaluate(parsed, context)
            validate_data(value, path="expression result")
            output(
                {
                    "value": value,
                    "read_only": True,
                    "machine": machine.name if machine is not None else None,
                    "state_source": (
                        "provided"
                        if state_json is not None
                        else "initial" if machine is not None else "empty"
                    ),
                }
            )
        except Exception as exc:
            error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)
