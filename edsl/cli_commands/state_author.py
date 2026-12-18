"""Incremental construction of validated, serializable state machines."""

from dataclasses import replace
from functools import wraps
import json
from pathlib import Path
import click
from filelock import FileLock
from edsl.cli_shared import output, error, EXIT_VALIDATION, read_json_file
from edsl.sharedstate import dsl
from edsl.sharedstate.expression_syntax import parse_expression


def save(machine, path):
    machine.validate()
    from edsl.sharedstate.dsl_runtime import Runtime

    runtime = Runtime()
    runtime.initial_state(machine)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(
        json.dumps(machine.to_dict(), indent=2, allow_nan=False) + "\n"
    )
    temporary.replace(path)


def edit(fn):
    @wraps(fn)
    def invoke(path, **kwargs):
        try:
            with FileLock(str(path) + ".lock", timeout=30):
                machine = dsl.Machine.from_dict(read_json_file(str(path)))
                machine = fn(machine, **kwargs)
                save(machine, path)
            output({"path": str(path), "operation": fn.__name__, "valid": True})
        except Exception as exc:
            error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)

    return click.argument("path", type=click.Path(exists=True, path_type=Path))(invoke)


def insert(mapping, name, value):
    if not name or name in mapping:
        raise ValueError(f"Name is empty or already exists: {name}")
    return {**mapping, name: value}


def fields(values, *, type_only=False):
    result = {}
    for binding in values:
        name, separator, expression = binding.partition("=")
        if not separator:
            raise ValueError("Use NAME=EXPRESSION")
        result = insert(result, name, parse_expression(expression, type_only=type_only))
    return result


def register(state):
    @state.command("init")
    @click.option("--name", required=True)
    @click.option("--output", "path", required=True, type=click.Path(path_type=Path))
    def init(name, path):
        """Create an empty native machine in a new JSON file."""
        try:
            with FileLock(str(path) + ".lock", timeout=30):
                if path.exists():
                    raise ValueError("Choose a new output path")
                save(dsl.Machine(name, {}, {}, {}, {}), path)
            output({"path": str(path), "valid": True})
        except Exception as exc:
            error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)

    @state.command("constant")
    @click.option("--name", required=True)
    @click.option("--value", required=True, help="Literal JSON data.")
    @edit
    def constant(machine, name, value):
        """Add a named constant containing literal JSON data."""
        return replace(
            machine, constants=insert(machine.constants, name, json.loads(value))
        )

    @state.command("field")
    @click.option("--name", required=True)
    @click.option(
        "--type",
        "type_",
        required=True,
        help="E.g. number(minimum=0) or map(text,number).",
    )
    @click.option(
        "--initial", required=True, help="Literal data or a state expression."
    )
    @edit
    def field(machine, name, type_, initial):
        """Add a typed state field and initial value."""
        value = dsl.StateField(
            parse_expression(type_, type_only=True), parse_expression(initial)
        )
        return replace(machine, fields=insert(machine.fields, name, value))

    @state.command("command")
    @click.option("--name", required=True)
    @click.option("--input", multiple=True, help="NAME=TYPE, repeated for each input.")
    @click.option("--when", help="Required condition for the transition.")
    @click.option(
        "--timing",
        type=click.Choice(["after_answer", "before_question"]),
        default="after_answer",
    )
    @edit
    def command(machine, name, input, when, timing):
        """Declare a transition and its typed inputs before adding effects."""
        value = dsl.Command(
            fields(input, type_only=True),
            (),
            parse_expression(when) if when else None,
            timing,
        )
        return replace(machine, commands=insert(machine.commands, name, value))

    @state.command("effect")
    @click.option("--command")
    @click.option("--on-close", is_flag=True)
    @click.option("--set", "set_", type=(str, str), help="TARGET EXPRESSION")
    @click.option(
        "--put", type=(str, str, str), help="TARGET KEY_EXPRESSION VALUE_EXPRESSION"
    )
    @click.option("--append", type=(str, str), help="TARGET EXPRESSION")
    @click.option("--assert", "assert_", type=(str, str), help="CONDITION ERROR_CODE")
    @click.option("--reject", help="Literal rejection code.")
    @click.option("--when", help="Apply this effect only if the condition holds.")
    @edit
    def effect(machine, command, on_close, set_, put, append, assert_, reject, when):
        """Append one atomic transition effect; expressions read the pre-state."""
        if bool(command) == on_close:
            raise ValueError("Choose exactly one of --command or --on-close")
        if sum(v is not None for v in (set_, put, append, assert_, reject)) != 1:
            raise ValueError(
                "Choose exactly one effect: --set, --put, --append, --assert or --reject"
            )
        if set_:
            value = dsl.assign(set_[0], parse_expression(set_[1]))
        elif put:
            value = dsl.put(put[0], parse_expression(put[1]), parse_expression(put[2]))
        elif append:
            value = dsl.append(append[0], parse_expression(append[1]))
        elif assert_:
            value = dsl.require(parse_expression(assert_[0]), code=assert_[1])
        else:
            value = dsl.reject(reject)
        if when:
            value = dsl.when(parse_expression(when), value)
        if on_close:
            return replace(machine, close_effects=(*machine.close_effects, value))
        if command not in machine.commands:
            raise ValueError(f"Unknown command: {command}")
        prior = machine.commands[command]
        return replace(
            machine,
            commands={
                **machine.commands,
                command: replace(prior, effects=(*prior.effects, value)),
            },
        )

    @state.command("view")
    @click.option(
        "--field",
        multiple=True,
        required=True,
        help="NAME=EXPRESSION; rendered read-only output.",
    )
    @edit
    def view(machine, field):
        """Add read-only projections of the machine state."""
        view = dict(machine.view)
        for name, value in fields(field).items():
            view = insert(view, name, value)
        return replace(machine, view=view)

    @state.command("complete")
    @click.option("--when", required=True)
    @edit
    def complete(machine, when):
        """Declare the machine's completion condition."""
        if machine.complete_when is not None:
            raise ValueError("Completion condition already exists")
        return replace(machine, complete_when=parse_expression(when))
