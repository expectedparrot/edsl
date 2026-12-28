"""Backend-neutral shared-state definitions and operation envelopes.

These objects describe *what* should happen.  They contain no file paths,
database connections, locks, or transaction machinery.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
from typing import Any, Mapping
from uuid import uuid4

from edsl._data_contracts import canonical_data
from edsl.base import Base
from ..utilities.object_markdown import MarkdownPreviewMixin

from .dsl import Machine
from .exceptions import SharedStateAuthoringError, StateStepDecodeError
from .refs import AnswerRef, ContextRef
from .serialization import encode_definition, decode_definition
from .state_git import SharedStateGitDescriptor


def canonical_json(value: Any) -> str:
    """Return a stable encoding suitable for identity and idempotency keys."""

    return canonical_data(value)


@dataclass(frozen=True)
class ScopeKey:
    """A structured scope key; unlike concatenated strings it cannot collide."""

    value: Any

    @property
    def canonical(self) -> str:
        return canonical_json(self.value)

    def to_dict(self) -> dict[str, Any]:
        return {"value": self.value}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ScopeKey":
        return cls(data["value"])


@dataclass(frozen=True)
class SharedState:
    """A serializable collection of named state machines."""

    machines: Mapping[str, Machine]
    definition_version: int = 1

    def __init__(self, **machines: Machine):
        if not machines:
            raise SharedStateAuthoringError("SharedState requires at least one machine")
        for name, machine in machines.items():
            if not name.isidentifier() or name.startswith("_"):
                raise SharedStateAuthoringError(f"invalid machine name {name!r}")
            if not isinstance(machine, Machine):
                raise SharedStateAuthoringError(
                    f"{name!r} must be a Machine, not {type(machine).__name__}"
                )
            machine.validate()
        object.__setattr__(self, "machines", dict(machines))
        object.__setattr__(self, "definition_version", 1)

    def compile(self, target="rust"):
        """Generate one Rust project containing all named machines."""
        from .rust_compiler import RustCompiler

        return RustCompiler(self, target=target)

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": "shared_state_definition",
            "version": self.definition_version,
            "machines": {
                name: machine.to_dict() for name, machine in self.machines.items()
            },
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "SharedState":
        """Decode a definition. Every call returns a new, independent object."""
        if data.get("type") != "shared_state_definition" or data.get("version") != 1:
            raise SharedStateAuthoringError("unsupported SharedState serialization")
        return cls(
            **{
                name: Machine.from_dict(machine)
                for name, machine in data["machines"].items()
            }
        )


def _serialized_key(data: Any) -> str | None:
    """A key for plain JSON data, or None (no caching) for anything else.

    The round trip rejects data that JSON would change, such as integer map keys
    or tuples, so two different inputs can never share a key.
    """
    try:
        # Check the input before encoding repeated subtrees and preserve field order.
        from .resources import Budget, ExecutionLimits

        Budget(ExecutionLimits()).tree(data, ast=True)
        encoded = json.dumps(data, separators=(",", ":"), allow_nan=False)
        if json.loads(encoded) != data:
            return None
    except (TypeError, ValueError):
        return None
    return hashlib.sha256(encoded.encode()).hexdigest()


def _stable_id(payload: Mapping[str, Any]) -> str:
    return hashlib.sha256(canonical_json(payload).encode()).hexdigest()[:24]


@dataclass(frozen=True)
class StateStep:
    state_id: str
    definition: SharedState
    scope: Any
    target: str
    step_id: str

    @property
    def answer_refs(self) -> tuple[AnswerRef, ...]:
        """Answers needed to resolve this step's scope and command inputs."""

        def walk(value):
            if isinstance(value, AnswerRef):
                yield value
            elif isinstance(value, Mapping):
                for nested in value.values():
                    yield from walk(nested)
            elif isinstance(value, (tuple, list)):
                for nested in value:
                    yield from walk(nested)

        return tuple(walk([self.scope, getattr(self, "inputs", {})]))


@dataclass(frozen=True)
class StateWrite(StateStep):
    command: str
    inputs: Mapping[str, Any]

    @classmethod
    def create(
        cls,
        *,
        state_id: str,
        definition: SharedState,
        scope: Any,
        target: str,
        command: str,
        inputs: Mapping[str, Any],
        step_id: str | None = None,
    ) -> "StateWrite":
        return cls(
            state_id=state_id,
            definition=definition,
            scope=scope,
            target=target,
            step_id=step_id or str(uuid4()),
            command=command,
            inputs=dict(inputs),
        )


@dataclass(frozen=True)
class StateRead(StateStep):
    view_parameters: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self):
        if not isinstance(self.view_parameters, Mapping):
            raise SharedStateAuthoringError("View parameters must be a JSON map")
        # Literal author data, never answer references or participant overrides.
        object.__setattr__(
            self, "view_parameters", json.loads(canonical_data(self.view_parameters))
        )


def validate_step_binding(step, question, available):
    """Check a read/write at its actual question anchor before executing a survey."""
    from edsl._data_contracts import validate_data
    from .dsl import Expr, walk
    from .dsl_runtime import Runtime

    action = step.command if isinstance(step, StateWrite) else "read"
    label = f"Question {question!r}, {step.target}.{action}"
    values = (step.scope, getattr(step, "inputs", {}))
    try:
        validate_data(_encode_ref(values), path=label)
    except (TypeError, ValueError) as exc:
        raise SharedStateAuthoringError(f"{label}: {exc}") from exc
    for ref in walk(values):
        if isinstance(ref, ContextRef) and (
            not ref.path or ref.path[0] not in ("agent", "run", "interview_id")
        ):
            raise SharedStateAuthoringError(
                f"{label}: unknown context reference {ref.path!r}"
            )
        if isinstance(ref, AnswerRef) and not isinstance(ref.question_name, str):
            raise SharedStateAuthoringError(
                f"{label}: expected a question name in answer reference"
            )
    machine = step.definition.machines.get(step.target)
    if machine is None:
        raise SharedStateAuthoringError(f"{label}: unknown machine target")
    unavailable = {ref.question_name for ref in step.answer_refs} - available
    if unavailable:
        raise SharedStateAuthoringError(
            f"{label}: unavailable answers {sorted(unavailable)}"
        )
    if isinstance(step, StateRead):
        return
    if not isinstance(step.inputs, Mapping):
        raise SharedStateAuthoringError(
            f"{label}: expected a mapping of command inputs"
        )
    if action == "$close":
        if step.inputs:
            raise SharedStateAuthoringError(f"{label}: explicit close takes no inputs")
        return
    command = machine.commands.get(action)
    if command is None:
        raise SharedStateAuthoringError(f"{label}: unknown command")
    if command.timing not in ("before_question", "after_answer"):
        raise SharedStateAuthoringError(
            f"{label}: unknown command timing {command.timing!r}"
        )
    expected, supplied = set(command.inputs), set(step.inputs)
    if expected != supplied:
        raise SharedStateAuthoringError(
            f"{label}: missing inputs {sorted(expected - supplied)}, extra inputs {sorted(supplied - expected)}"
        )

    dynamic = {
        key
        for key, value in step.inputs.items()
        if any(isinstance(item, (AnswerRef, ContextRef)) for item in walk(value))
    }
    runtime = Runtime()
    context = {
        "constant": machine.constants,
        "input": step.inputs,
        "state": {},
        "current": {},
    }
    for key, type_ in command.inputs.items():
        if key in dynamic or any(
            isinstance(item, Expr)
            and item.op == "ref"
            and item.kwargs.get("namespace") == "input"
            and item.kwargs["name"].split(".")[0] in dynamic
            for item in walk(type_)
        ):
            continue
        try:
            runtime._validate_type(key, step.inputs[key], type_, context)
        except (ValueError, TypeError, LookupError, ArithmeticError) as exc:
            raise SharedStateAuthoringError(
                f"{label}: invalid input {key!r}: {exc}"
            ) from exc


@dataclass(frozen=True)
class StateCondition:
    """A typed reference to a machine's declarative completion predicate."""

    state_id: str
    definition: SharedState
    scope: Any
    target: str

    def __eq__(self, other: Any) -> bool:
        """Compare definitions without evaluating symbolic DSL equality."""
        if other.__class__ is not self.__class__:
            return NotImplemented
        return self.to_dict() == other.to_dict()

    def to_dict(self) -> dict[str, Any]:
        """Return a portable reference to the predicate and its state target."""
        return {
            "type": "state_condition",
            "version": 1,
            "state_id": self.state_id,
            "definition": encode_definition(self.definition),
            "scope": _encode_ref(self.scope),
            "target": self.target,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "StateCondition":
        if data.get("type") != "state_condition" or data.get("version") != 1:
            raise SharedStateAuthoringError("unsupported state condition format")
        return cls(
            state_id=data["state_id"],
            definition=decode_definition(data["definition"]),
            scope=_decode_ref(data["scope"]),
            target=data["target"],
        )


@dataclass(frozen=True)
class WriteOperation:
    state_id: str
    scope: ScopeKey
    target: str
    command: str
    inputs: Mapping[str, Any]
    step_id: str
    execution_id: str
    runtime_context: Mapping[str, Any]
    idempotency_key: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "state_id": self.state_id,
            "scope": self.scope.value,
            "target": self.target,
            "command": self.command,
            "inputs": dict(self.inputs),
            "step_id": self.step_id,
            "execution_id": self.execution_id,
            "runtime_context": dict(self.runtime_context),
            "idempotency_key": self.idempotency_key,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "WriteOperation":
        return cls(**{**data, "scope": ScopeKey(data["scope"])})


@dataclass(frozen=True)
class ReadOperation:
    state_id: str
    scope: ScopeKey
    target: str
    step_id: str
    execution_id: str
    runtime_context: Mapping[str, Any]
    read_id: str = field(default_factory=lambda: str(uuid4()))


class MachineHandle:
    def __init__(self, owner: "ScopedState", name: str, machine: Machine):
        self.owner, self.name, self.machine = owner, name, machine

    def command(self, name: str, /, **inputs: Any) -> StateWrite:
        # name is positional-only so a command input may itself be called "name".
        if name not in self.machine.commands:
            raise SharedStateAuthoringError(
                f"{self.machine.name} has no command {name!r}"
            )
        expected, supplied = set(self.machine.commands[name].inputs), set(inputs)
        if expected != supplied:
            raise SharedStateAuthoringError(
                f"{self.machine.name}.{name} input mismatch; "
                f"missing={sorted(expected-supplied)}, extra={sorted(supplied-expected)}"
            )
        return StateWrite.create(
            state_id=self.owner.state_id,
            definition=self.owner.definition,
            scope=self.owner.scope,
            target=self.name,
            command=name,
            inputs=inputs,
        )

    def read(
        self,
        *,
        step_id: str | None = None,
        view_parameters: Mapping[str, Any] | None = None,
    ) -> StateRead:
        return StateRead(
            state_id=self.owner.state_id,
            definition=self.owner.definition,
            scope=self.owner.scope,
            target=self.name,
            step_id=step_id or str(uuid4()),
            view_parameters={} if view_parameters is None else view_parameters,
        )

    def is_complete(self) -> StateCondition:
        if self.machine.complete_when is None:
            raise SharedStateAuthoringError(
                f"{self.machine.name} has no complete_when expression"
            )
        return StateCondition(
            state_id=self.owner.state_id,
            definition=self.owner.definition,
            scope=self.owner.scope,
            target=self.name,
        )

    def close(self, *, step_id: str | None = None) -> StateWrite:
        """Create an explicit, idempotent close transition."""
        return StateWrite.create(
            state_id=self.owner.state_id,
            definition=self.owner.definition,
            scope=self.owner.scope,
            target=self.name,
            command="$close",
            inputs={},
            step_id=step_id,
        )

    def __getattr__(self, name: str):
        if name in self.machine.commands:
            return lambda **inputs: self.command(name, **inputs)
        raise AttributeError(name)


class ScopedState:
    def __init__(self, owner: "SharedStateMap", scope: Any):
        self.definition = owner.definition
        self.state_id = owner.state_id
        self.scope = scope

    def __getattr__(self, name: str) -> MachineHandle:
        try:
            machine = self.definition.machines[name]
        except KeyError as exc:
            raise AttributeError(name) from exc
        return MachineHandle(self, name, machine)


class SharedStateMap(MarkdownPreviewMixin, Base):
    """Names a durable state resource whose entries are selected by scope.

    A state space holds exactly one machine plus its identity (``state_id``).
    It is an EDSL object: ``.git.save()`` stores it as a versioned ``.ep``
    package (see :mod:`edsl.sharedstate.state_git`), and ``.git.load(path,
    ref=...)`` pins any committed or tagged version.
    """

    git = SharedStateGitDescriptor()
    serialization_version = 2

    def __init__(
        self,
        definition: SharedState,
        *,
        state_id: str | None = None,
        description: str = "",
    ):
        if not isinstance(definition, SharedState):
            raise SharedStateAuthoringError("definition must be a SharedState")
        if len(definition.machines) != 1:
            raise SharedStateAuthoringError(
                "a SharedStateMap holds exactly one machine; use a separate "
                f"SharedStateMap for each machine (got {sorted(definition.machines)})"
            )
        if state_id is not None and (not isinstance(state_id, str) or not state_id.strip()):
            raise SharedStateAuthoringError("state_id must be a non-empty string")
        if not isinstance(description, str):
            raise SharedStateAuthoringError("description must be a string")
        self.definition = definition
        self.state_id = state_id or str(uuid4())
        self.description = description

    @property
    def machine_name(self) -> str:
        """The name surveys use to address the machine: ``by(scope).<name>``."""
        return next(iter(self.definition.machines))

    @property
    def machine(self) -> Machine:
        return self.definition.machines[self.machine_name]

    def by(self, scope: Any) -> ScopedState:
        return ScopedState(self, scope)

    def to_dict(self, add_edsl_version: bool = True) -> dict[str, Any]:
        data = {
            "type": "shared_state_map",
            "version": self.serialization_version,
            "state_id": self.state_id,
            "description": self.description,
            "definition": self.definition.to_dict(),
        }
        if add_edsl_version:
            from edsl import __version__

            data["edsl_version"] = __version__
            data["edsl_class_name"] = "SharedStateMap"
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "SharedStateMap":
        if (
            data.get("type") != "shared_state_map"
            or data.get("version") != cls.serialization_version
        ):
            raise SharedStateAuthoringError(
                "unsupported shared state map serialization"
            )
        return cls(
            SharedState.from_dict(data["definition"]),
            state_id=data["state_id"],
            description=data.get("description", ""),
        )

    @classmethod
    def example(cls) -> "SharedStateMap":
        """A one-machine counter, the smallest useful state space."""
        from .dsl import Command, StateType, arg, assign, field, state_field

        counter = Machine(
            name="Counter",
            constants={},
            fields={"count": state_field(StateType.number(), 0)},
            commands={
                "increment": Command(
                    inputs={"by": StateType.number()},
                    effects=(assign("count", field("count") + arg("by")),),
                )
            },
            view={"count": field("count")},
        )
        return cls(
            SharedState(counter=counter),
            state_id="example-counter",
            description="A shared counter.",
        )

    def code(self) -> str:
        return f"SharedStateMap.from_dict({self.to_dict(add_edsl_version=False)!r})"

    def _eval_repr_(self) -> str:
        return self.code()

    def _summary_repr(self) -> str:
        return (
            f"SharedStateMap({self.state_id!r}, "
            f"{self.machine_name}={self.machine.name})"
        )


def _encode_ref(value: Any) -> Any:
    if isinstance(value, AnswerRef):
        return {"$answer": value.question_name}
    if isinstance(value, ContextRef):
        return {"$current": list(value.path)}
    if isinstance(value, Mapping):
        return {key: _encode_ref(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_encode_ref(item) for item in value]
    return value


def resolve(value: Any, context) -> Any:
    if isinstance(value, AnswerRef):
        return value.resolve(context.answers)
    if isinstance(value, ContextRef):
        return value.resolve(context)
    if isinstance(value, Mapping):
        return {key: resolve(item, context) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [resolve(item, context) for item in value]
    return value


def resolve_write(step: StateWrite, context) -> WriteOperation:
    scope = ScopeKey(resolve(step.scope, context))
    inputs = resolve(step.inputs, context)
    key_payload = {
        "state_id": step.state_id,
        "scope": scope.value,
        "step_id": step.step_id,
        "execution_id": context.interview_id,
        "target": step.target,
        "command": step.command,
    }
    return WriteOperation(
        state_id=step.state_id,
        scope=scope,
        target=step.target,
        command=step.command,
        inputs=inputs,
        step_id=step.step_id,
        execution_id=context.interview_id,
        runtime_context=_runtime_context(context),
        idempotency_key=_stable_id(key_payload),
    )


def resolve_read(step: StateRead, context) -> ReadOperation:
    return ReadOperation(
        state_id=step.state_id,
        scope=ScopeKey(resolve(step.scope, context)),
        target=step.target,
        step_id=step.step_id,
        execution_id=context.interview_id,
        runtime_context={
            **_runtime_context(context),
            "view_parameters": json.loads(canonical_data(step.view_parameters)),
        },
    )


def _runtime_context(context) -> dict[str, Any]:
    """Expose declared execution capabilities to the pure DSL runtime.

    Agent and run values are flattened because machine expressions use
    ``current("name")``, ``current("role")``, and ``current("round")``.  Reserved
    execution identifiers cannot be overridden by traits.
    """

    values = dict(context.agent_traits or {})
    values.update(context.run_context or {})
    values["interview_id"] = context.interview_id
    values["execution_id"] = context.interview_id
    return values


def step_to_dict(step: StateStep) -> dict[str, Any]:
    result = {
        "kind": "write" if isinstance(step, StateWrite) else "read",
        "state_id": step.state_id,
        "definition": encode_definition(step.definition),
        "scope": _encode_ref(step.scope),
        "target": step.target,
        "step_id": step.step_id,
    }
    if isinstance(step, StateWrite):
        result |= {"command": step.command, "inputs": _encode_ref(step.inputs)}
    elif step.view_parameters:
        result["view_parameters"] = json.loads(canonical_data(step.view_parameters))
    return result


def _decode_ref(value: Any) -> Any:
    if isinstance(value, Mapping) and set(value) == {"$answer"}:
        return AnswerRef(value["$answer"])
    if isinstance(value, Mapping) and set(value) == {"$current"}:
        return ContextRef(tuple(value["$current"]))
    if isinstance(value, Mapping):
        return {key: _decode_ref(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_decode_ref(item) for item in value]
    return value


def step_from_dict(
    data: Mapping[str, Any],
    definitions: dict[str, SharedState] | None = None,
) -> StateStep:
    """Decode one state step.

    A serialized survey repeats its definition in every step. Pass the same
    ``definitions`` dict for all the steps of one survey and identical serialized
    definitions are decoded once and shared by those steps, as they are in a
    survey authored in Python. The dict belongs to the caller and must not
    outlive that one load: a SharedState holds ordinary dicts, so an object
    shared more widely could be changed in place under its other holders.
    """
    definition = None
    key = None if definitions is None else _serialized_key(data["definition"])
    if key is not None:
        definition = definitions.get(key)
    if definition is None:
        definition = decode_definition(data["definition"])
        if key is not None:
            definitions[key] = definition
    common = dict(
        state_id=data["state_id"],
        definition=definition,
        scope=_decode_ref(data["scope"]),
        target=data["target"],
        step_id=data["step_id"],
    )
    if data["kind"] == "read":
        return StateRead(**common, view_parameters=data.get("view_parameters", {}))
    if data["kind"] == "write":
        return StateWrite(
            **common,
            command=data["command"],
            inputs=_decode_ref(data["inputs"]),
        )
    raise SharedStateAuthoringError(f"unknown state step kind {data['kind']!r}")


def restore_survey_steps(questions, state_steps):
    """Rebuild saved anchors without silently losing or moving a state operation."""
    phases = ("before_writes", "reads", "writes")
    names = {q.question_name for q in questions if hasattr(q, "question_name")}
    if not isinstance(state_steps, Mapping) or set(state_steps) - set(phases):
        raise SharedStateAuthoringError("Invalid survey state_steps phases")
    for phase, anchors in state_steps.items():
        if not isinstance(anchors, Mapping) or set(anchors) - names:
            raise SharedStateAuthoringError(
                f"Invalid question anchor in state_steps.{phase}: {list(anchors) if isinstance(anchors, Mapping) else anchors!r}"
            )

    # One survey's steps share each definition they repeat; nothing wider.
    definitions: dict[str, SharedState] = {}

    def steps_at(phase, name):
        items = state_steps.get(phase, {}).get(name, [])
        if not isinstance(items, list):
            raise SharedStateAuthoringError(
                f"Question {name!r}: expected a list of {phase}"
            )
        for item in items:
            try:
                step = step_from_dict(item, definitions)
                expected = "reads"
                if isinstance(step, StateWrite):
                    machine = step.definition.machines[step.target]
                    command = machine.commands.get(step.command)
                    expected = (
                        "before_writes"
                        if command and command.timing == "before_question"
                        else "writes"
                    )
                if expected != phase:
                    raise SharedStateAuthoringError(
                        f"Question {name!r}: {step.target}.{getattr(step, 'command', 'read')} belongs in {expected}, found {phase}"
                    )
            except SharedStateAuthoringError:
                raise
            except (ValueError, KeyError, AttributeError, TypeError) as exc:
                raise StateStepDecodeError(
                    f"Question {name!r}: invalid {phase} step: {exc}"
                ) from exc
            yield step

    rebuilt = []
    for question in questions:
        name = getattr(question, "question_name", "")
        rebuilt.extend(steps_at("before_writes", name))
        rebuilt.extend(steps_at("reads", name))
        rebuilt.append(question)
        rebuilt.extend(steps_at("writes", name))
    return rebuilt
