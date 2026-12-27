"""Plan vocabulary, wire format and validation shared by both execution paths."""

from __future__ import annotations

import json
from dataclasses import InitVar, dataclass, field, replace
from math import prod

from edsl._data_contracts import validate_data

from ..dsl import Expr, Machine, decode, encode
from . import measurements as derived
from ..refs import AnswerRef
from ..resources import Budget, ExecutionLimits


def _positive(value, name):
    if type(value) is not int or not 1 <= value <= 2**63 - 1:
        raise ValueError(f"{name} must be a positive integer")


@dataclass(frozen=True)
class Population:
    """Independent instances, optionally with one input record per member."""

    machine: Machine
    n: int | None = None
    members: list[dict] | None = None

    def __post_init__(self):
        if self.members is not None:
            if not isinstance(self.members, (list, tuple)) or not all(
                isinstance(x, dict) for x in self.members
            ):
                raise ValueError("members must be a list of records")
            validate_data(self.members)
            if self.n is None:
                object.__setattr__(self, "n", len(self.members))
            if self.n != len(self.members):
                raise ValueError("members must have one record per instance")
        _positive(self.n, "population size")


@dataclass(frozen=True)
class _Source:
    op: str
    args: tuple

    def wire(self):
        return {
            "op": self.op,
            "args": [x.wire() if isinstance(x, _Source) else x for x in self.args],
        }

    def __bool__(self):
        raise TypeError("Use AnyOf or AllOf to combine plan conditions")


def View(target, key, index=None):
    """One public value. For a population, specify a zero-based index."""
    return _Source("view", (target, key, index))


def Views(target, key):
    """An ordered list of values from the named population."""
    return _Source("views", (target, key))


def Gather(target, key, indices):
    """Read a list of view values indexed by a member attribute, e.g. neighbors."""
    return _Source("gather", (target, key, indices))


def Lookup(target, key, *, by, match):
    """Read the target row whose unique text view 'by' matches this member's view.

    Null keys are unassigned and yield null. Non-null matches must exist.
    """
    return _Source("lookup", (target, key, by, match))


def Param(name):
    return _Source("param", (name,))


def Member(key):
    return _Source("member", (key,))


def Own(key):
    """Read this member's current view inside Each, including Ask scenarios."""
    return _Source("own", (key,))


def Complete(target):
    """True when every instance of the target satisfies complete_when."""
    return _Source("complete", (target,))


def AnyOf(*conditions):
    return _Source("any", conditions)


def AllOf(*conditions):
    return _Source("all", conditions)


def _source(value):
    if isinstance(value, AnswerRef):
        return _Source("answer", (value.question_name,))
    return value if isinstance(value, _Source) else _Source("literal", (value,))


def _decode(data):
    if (
        not isinstance(data, dict)
        or set(data) != {"op", "args"}
        or not isinstance(data["args"], list)
    ):
        raise ValueError("Malformed simulation binding")
    op, args = data["op"], data["args"]
    if op in ("any", "all"):
        args = [_decode(x) for x in args]
    return _Source(op, tuple(args))


@dataclass(frozen=True)
class Call:
    target: str
    command: str
    inputs: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Each(Call):
    mode: str = "simultaneous"
    where: str | None = None


@dataclass(frozen=True)
class Sweep:
    """Snapshot a sequence and run the command or command list for each item.

    Bind each value to the named input. Other inputs read the latest views.
    An empty sequence performs no commands.
    """

    target: str
    command: str | list[str]
    items: _Source
    item: str = "id"
    inputs: dict = field(default_factory=dict)

    def commands(self):
        return self.command if isinstance(self.command, list) else [self.command]


@dataclass(frozen=True)
class Ask:
    """Ask a single question.by(model) and bind its answer to a Call or Each."""

    job: object
    then: Call
    scenario: dict = field(default_factory=dict)

    def __post_init__(self):
        from .decisions import decision_spec

        object.__setattr__(self, "job", decision_spec(self.job))

    def validate(self):
        from .decisions import validate_spec

        if not isinstance(self.then, Call) or not isinstance(self.then.inputs, dict):
            raise ValueError("Ask.then requires a Call or Each")
        if not isinstance(self.scenario, dict) or not all(
            isinstance(k, str) and k.isidentifier() for k in self.scenario
        ):
            raise ValueError("Ask.scenario requires a mapping with identifier keys")
        validate_spec(self.job, self.scenario)
        refs = [_source(v) for v in self.then.inputs.values()]
        names = [v.args for v in refs if v.op == "answer"]
        question = self.job["question"]["question_name"]
        if not names or any(name != (question,) for name in names):
            raise ValueError(
                f"Ask.then must use {question}.answer and no other answers"
            )


@dataclass(frozen=True)
class Pair:
    """Match disjoint groups without replacement and exchange partner views."""

    target: str
    command: str
    left: str
    right: str
    inputs: dict[str, str]
    by: str | None = None


@dataclass(frozen=True)
class Schedule:
    steps: list


@dataclass(frozen=True)
class Parallel:
    """Calls on distinct targets, with all inputs taken from a common snapshot."""

    steps: list


@dataclass(frozen=True)
class Repeat:
    times: int
    steps: list


@dataclass(frozen=True)
class When:
    condition: _Source
    steps: list


def _steps(steps):
    return steps.steps if isinstance(steps, Schedule) else steps


def _encode_steps(steps):
    result = []
    for step in _steps(steps):
        if isinstance(step, Ask):
            item = {
                "op": "ask",
                "job": step.job,
                "scenario": {k: _source(v).wire() for k, v in step.scenario.items()},
                "then": _encode_steps([step.then])[0],
            }
        elif isinstance(step, Sweep):
            item = dict(
                op="sweep",
                target=step.target,
                command=step.command,
                items=step.items.wire(),
                item=step.item,
                inputs={k: _source(v).wire() for k, v in step.inputs.items()},
            )
        elif isinstance(step, Pair):
            item = {"op": "pair", **vars(step)}
            if step.by is None:
                item.pop("by")
        elif isinstance(step, Call):
            item = {
                "op": "call",
                "target": step.target,
                "command": step.command,
                "inputs": {k: _source(v).wire() for k, v in step.inputs.items()},
            }
            if isinstance(step, Each):
                item.update(op="each", mode=step.mode)
                if step.where is not None:
                    item["where"] = step.where
        else:
            item = {"steps": _encode_steps(step.steps)}
            if isinstance(step, Repeat):
                item.update(op="repeat", times=step.times)
            elif isinstance(step, When):
                item.update(op="when", condition=step.condition.wire())
            else:
                item.update(op="parallel")
        result.append(item)
    return result


def _decode_steps(steps):
    result = []
    for step in steps:
        op = step["op"]
        args = {k: v for k, v in step.items() if k != "op"}
        if op == "ask":
            args["scenario"] = {k: _decode(v) for k, v in args["scenario"].items()}
            args["then"] = _decode_steps([args["then"]])[0]
            result.append(Ask(**args))
        elif op == "sweep":
            args["items"] = _decode(args["items"])
            args["inputs"] = {k: _decode(v) for k, v in args["inputs"].items()}
            result.append(Sweep(**args))
        elif op == "pair":
            result.append(Pair(**args))
        elif op in ("call", "each"):
            args["inputs"] = {k: _decode(v) for k, v in args["inputs"].items()}
            result.append((Each if op == "each" else Call)(**args))
        elif op in ("parallel", "repeat", "when"):
            args["steps"] = _decode_steps(args["steps"])
            if op == "when":
                args["condition"] = _decode(args["condition"])
            result.append(
                {"parallel": Parallel, "repeat": Repeat, "when": When}[op](**args)
            )
        else:
            raise ValueError(f"Unknown simulation step {op!r}")
    return result


@dataclass(frozen=True)
class Simulation:
    """A bounded schedule, experimental design and explicit output columns."""

    machines: dict[str, Machine | Population] = field(default_factory=dict)
    schedule: Schedule | list = field(default_factory=list)
    max_rounds: int | None = None
    until: _Source | float | None = None
    setup: Schedule | list = field(default_factory=list)
    parameters: dict = field(default_factory=dict)
    axes: dict = field(default_factory=dict)
    record: dict = field(default_factory=dict)
    repetitions: int = 1
    seed: int = 0
    history: bool | None = None
    trace: bool = False
    measurements: dict[str, Expr] = field(default_factory=dict, kw_only=True)
    processes: InitVar[dict | None] = None
    resources: InitVar[dict | None] = None
    population: InitVar[object] = None

    def __post_init__(self, processes, resources, population):
        if processes is not None:
            from .process import lower_processes

            if (
                self.machines
                or self.schedule
                or self.setup
                or self.parameters
                or self.record
            ):
                raise ValueError(
                    "Process plans generate their own machines, schedule, parameters and record"
                )
            bindings = lower_processes(processes, resources, population, self.until)
            for key, value in bindings.items():
                if key != "max_rounds" or self.max_rounds is None:
                    object.__setattr__(self, key, value)
        elif resources is not None or population is not None:
            raise ValueError("resources and population require processes")
        if self.history is None:
            object.__setattr__(self, "history", processes is None)
        self.validate()

    def machine(self, name):
        entry = self.machines[name]
        return entry.machine if isinstance(entry, Population) else entry

    def size(self, name):
        entry = self.machines[name]
        return entry.n if isinstance(entry, Population) else 1

    @property
    def run_count(self):
        return self.repetitions * prod(len(a) for a in self.axes.values())

    def fit(self, data, *, parameters, moments, **kwargs):
        """Calibrate to empirical records and evaluate optional held-out observations."""
        from .calibration import calibrate

        return calibrate(self, data, parameters=parameters, moments=moments, **kwargs)

    def grid(self, **axes):
        """Return a new plan crossing the supplied axes with existing ones."""
        return replace(self, axes={**self.axes, **axes})

    def measure(self, **expressions):
        """Append derived columns to recorded rows without scheduling any steps.

        Each expression sees only the explicit record via field(name), and
        current_value("round") or current_value("seed"). Measurements are
        simultaneous, so one measurement cannot depend on another.
        """
        if duplicates := self.measurements.keys() & expressions.keys():
            raise ValueError(f"Duplicate measurements: {sorted(duplicates)}")
        return replace(self, measurements={**self.measurements, **expressions})

    def _measurement_machine(self):
        return derived.observer(self.record, self.measurements, self.machines)

    def replicate(self, n: int):
        """Set the number of consecutive trial seeds per parameter cell."""
        return replace(self, repetitions=n)

    def validate(self):
        _positive(self.max_rounds, "max_rounds")
        _positive(self.repetitions, "repetitions")
        if type(self.seed) is not int or not 0 <= self.seed <= 2**63 - self.repetitions:
            raise ValueError("Expected a nonnegative signed 64-bit seed range")
        if type(self.history) is not bool or type(self.trace) is not bool:
            raise ValueError("history and trace must be Boolean")
        for group in (
            self.machines,
            self.record,
            self.parameters,
            self.axes,
        ):
            if not isinstance(group, dict) or not all(
                isinstance(k, str) and k.isidentifier() for k in group
            ):
                raise ValueError("Expected a mapping with identifier keys")
        if collisions := self.record.keys() & derived.RESERVED:
            raise ValueError(f"Reserved result columns: {sorted(collisions)}")
        if not isinstance(self.measurements, dict):
            raise ValueError("Measurements must be a mapping")
        if self.measurements:
            derived.validate(self.record, self.measurements)
        if not self.machines:
            raise ValueError("A simulation requires machines")
        for name in self.machines:
            if name.startswith("_") or name in ("self", "param"):
                raise ValueError(f"Invalid machine name {name}")
            machine = self.machine(name)
            if not isinstance(machine, Machine):
                raise ValueError(f"{name}: expected Machine or Population")
            machine.validate()
        validate_data(self.parameters)
        validate_data(self.axes)
        for k, values in self.axes.items():
            if not isinstance(values, (list, tuple)) or not values:
                raise ValueError(f"Expected a nonempty grid axis for {k}")
        if self.run_count > 2**63 - 1:
            raise ValueError("Grid size exceeds signed 64-bit range")
        used = set()

        def check(source, member=None, condition=False):
            if not isinstance(source, _Source):
                raise ValueError("Expected a simulation binding")
            op, args = source.op, source.args
            if op in ("any", "all"):
                if not args:
                    raise ValueError("Empty stopping condition")
                for x in args:
                    check(x, condition=True)
                return
            arities = {
                "literal": 1,
                "member": 1,
                "own": 1,
                "param": 1,
                "view": 3,
                "gather": 3,
                "lookup": 4,
                "views": 2,
                "complete": 1,
            }
            if arities.get(op) != len(args):
                raise ValueError(f"Invalid binding {op!r}")
            if condition and op not in ("view", "complete"):
                raise ValueError("Conditions require a Boolean View or Complete")
            name = args[0]
            if op == "literal":
                validate_data(name)
                return
            if not isinstance(name, str):
                raise ValueError("Expected a binding name")
            if op == "param":
                if name not in self.parameters and name not in self.axes:
                    raise ValueError(f"Missing parameter {name}")
                used.add(name)
            elif op == "own":
                if member is None or name not in member.machine.view:
                    raise ValueError("Own requires a member view in Each")
            elif op == "member":
                if (
                    member is None
                    or member.members is None
                    or any(name not in x for x in member.members)
                ):
                    raise ValueError(f"Missing member attribute {name} in Each")
            else:
                if name not in self.machines:
                    raise ValueError(f"Unknown machine {name}")
                machine = self.machine(name)
                if op == "complete":
                    if machine.complete_when is None:
                        raise ValueError(f"{name} has no complete_when")
                    return
                if not isinstance(args[1], str) or args[1] not in machine.view:
                    raise ValueError(f"Unknown view {name}.{args[1]}")
                population = isinstance(self.machines[name], Population)
                if op == "lookup":
                    by, match = args[2:]
                    if not population or member is None:
                        raise ValueError("Lookup needs two population bindings in Each")
                    if (
                        not isinstance(by, str)
                        or by not in machine.view
                        or not isinstance(match, str)
                        or match not in member.machine.view
                    ):
                        raise ValueError("Lookup keys must name public views")
                if op == "gather":
                    if not population or member is None or member.members is None:
                        raise ValueError("Gather needs a population and member records")
                    for row in member.members:
                        indices = row.get(args[2])
                        if not isinstance(indices, (tuple, list)) or not all(
                            type(i) is int and 0 <= i < self.size(name) for i in indices
                        ):
                            raise ValueError(f"Invalid Gather indices for {name}")
                if op == "views" and not population:
                    raise ValueError(f"Views requires a population: {name}")
                if op == "view":
                    index = args[2]
                    if (
                        population
                        and (type(index) is not int or not 0 <= index < self.size(name))
                    ) or (not population and index is not None):
                        raise ValueError(f"Invalid member index for {name}")

        def walk(steps, *, parallel=False):
            steps = _steps(steps)
            if not isinstance(steps, (list, tuple)) or not steps:
                raise ValueError("Expected a nonempty list of steps")
            seen = set()
            for step in steps:
                ask = step if isinstance(step, Ask) else None
                if ask is not None:
                    ask.validate()
                    step = ask.then
                if isinstance(step, Sweep):
                    if (
                        parallel
                        or not isinstance(step.item, str)
                        or not isinstance(step.inputs, dict)
                        or step.item in step.inputs
                    ):
                        raise ValueError(
                            "Sweep requires its own step and a distinct item input"
                        )
                    check(step.items)
                    commands = step.commands()
                    if not commands or not all(isinstance(c, str) for c in commands):
                        raise ValueError("Sweep requires at least one command name")
                    walk(
                        [
                            Call(step.target, c, {**step.inputs, step.item: None})
                            for c in commands
                        ]
                    )
                    continue
                if isinstance(step, Pair):
                    if parallel or not isinstance(
                        self.machines.get(step.target), Population
                    ):
                        raise ValueError("Pair requires its own population step")
                    machine = self.machine(step.target)
                    cmd = machine.commands.get(step.command)
                    if step.by is not None and (
                        not isinstance(step.by, str) or step.by not in machine.view
                    ):
                        raise ValueError("Pair.by requires a grouping view")
                    if (
                        cmd is None
                        or not isinstance(step.inputs, dict)
                        or set(step.inputs) != set(cmd.inputs)
                        or step.left == step.right
                        or not {step.left, step.right, *step.inputs.values()}
                        <= machine.view.keys()
                    ):
                        raise ValueError(
                            f"Invalid Pair inputs or views on {step.target}"
                        )
                elif isinstance(step, Call):
                    target = step.target
                    if target not in self.machines:
                        raise ValueError(f"Unknown machine {target}")
                    entry = self.machines[target]
                    if isinstance(entry, Population) != isinstance(step, Each):
                        raise ValueError(
                            f"Use Each for populations and Call for singletons: {target}"
                        )
                    if (
                        isinstance(step, Each)
                        and step.where is not None
                        and (
                            not isinstance(step.where, str)
                            or step.where not in entry.machine.view
                        )
                    ):
                        raise ValueError("Each.where requires a Boolean member view")
                    if isinstance(step, Each) and step.mode not in (
                        "simultaneous",
                        "sequential",
                        "random",
                    ):
                        raise ValueError(f"Unknown Each mode {step.mode}")
                    if parallel and (
                        target in seen
                        or isinstance(step, Each)
                        and step.mode != "simultaneous"
                    ):
                        raise ValueError(
                            "Parallel requires distinct targets and simultaneous Each"
                        )
                    seen.add(target)
                    cmd = self.machine(target).commands.get(step.command)
                    if (
                        cmd is None
                        or not isinstance(step.inputs, dict)
                        or set(step.inputs) != set(cmd.inputs)
                    ):
                        raise ValueError(
                            f"Invalid command or inputs for {target}.{step.command}"
                        )
                    bindings = [_source(value) for value in step.inputs.values()]
                    if ask is not None:
                        bindings = [v for v in bindings if v.op != "answer"]
                        bindings.extend(_source(v) for v in ask.scenario.values())
                    for binding in bindings:
                        if (
                            binding.op == "lookup"
                            and isinstance(step, Each)
                            and step.mode != "simultaneous"
                        ):
                            raise ValueError("Lookup requires simultaneous Each")
                        check(
                            binding,
                            entry if isinstance(entry, Population) else None,
                        )
                elif parallel or not isinstance(step, (When, Repeat, Parallel)):
                    raise ValueError("Invalid schedule step")
                else:
                    if isinstance(step, When):
                        check(step.condition, condition=True)
                    if isinstance(step, Repeat):
                        _positive(step.times, "repeat count")
                    walk(step.steps, parallel=isinstance(step, Parallel))

        if _steps(self.setup) not in ([], ()):
            walk(self.setup)
        walk(self.schedule)
        if self.until is not None:
            check(self.until, condition=True)
        for value in self.record.values():
            check(value)
        if unused := (self.axes.keys() | self.parameters.keys()) - used:
            raise ValueError(f"Unused parameters: {sorted(unused)}")

    def outputs(self):
        return {**self.raw_outputs(), **self.measurements}

    def raw_outputs(self):
        if self.record:
            return self.record
        return {
            f"{k}.{key}": (Views if isinstance(m, Population) else View)(k, key)
            for k, m in self.machines.items()
            for key in self.machine(k).view
        }

    def to_dict(self):
        self.validate()
        data = {
            "type": "simulation",
            "version": 1,
            "machines": {
                name: {
                    "machine": self.machine(name).to_dict(),
                    **(
                        {"n": m.n, "members": m.members}
                        if isinstance(m, Population)
                        else {}
                    ),
                }
                for name, m in self.machines.items()
            },
            "schedule": _encode_steps(self.schedule),
            "setup": _encode_steps(self.setup),
            "until": None if self.until is None else self.until.wire(),
            "record": {k: v.wire() for k, v in self.record.items()},
            **{
                k: getattr(self, k)
                for k in (
                    "max_rounds",
                    "parameters",
                    "axes",
                    "repetitions",
                    "seed",
                    "trace",
                    "history",
                )
            },
        }
        if self.measurements:
            data["measurements"] = encode(self.measurements)
        return json.loads(json.dumps(data, allow_nan=False))

    def to_json(self):
        return json.dumps(self.to_dict(), allow_nan=False)

    @classmethod
    def from_dict(cls, data):
        Budget(ExecutionLimits()).tree(data, ast=True)
        try:
            body = dict(data)
            if body.pop("type") != "simulation" or body.pop("version") != 1:
                raise ValueError("Unsupported simulation format")
            if {"processes", "population", "resources"}.intersection(body):
                raise ValueError("Serialized plans must contain lowered machines")
            if "history" in body and type(body["history"]) is not bool:
                raise ValueError("history must be Boolean")
            machines = {}
            for name, raw in body.pop("machines").items():
                item = dict(raw)
                machine = Machine.from_dict(item.pop("machine"))
                machines[name] = Population(machine, **item) if item else machine
            for k in ("schedule", "setup"):
                body[k] = _decode_steps(body[k])
            if body["until"] is not None:
                body["until"] = _decode(body["until"])
            body["record"] = {k: _decode(v) for k, v in body["record"].items()}
            if "measurements" in body:
                body["measurements"] = {
                    k: decode(v) for k, v in body["measurements"].items()
                }
            return cls(machines=machines, **body)
        except (AttributeError, TypeError, KeyError, IndexError) as exc:
            raise ValueError(f"Malformed simulation plan: {exc}") from exc

    @classmethod
    def from_json(cls, text):
        return cls.from_dict(json.loads(text))

    def replay_steps(self, result):
        """Inspect private state after each command group without calling a model.

        Replays saved decisions in Python. Frames include setup, run metadata,
        events, decisions and a snapshot of every machine indexed by member.
        Use for small traces since storage grows with steps times state size.
        """
        from .runner import replay_steps

        return replay_steps(self, result)

    def run(
        self,
        *,
        backend="python",
        grid=None,
        replay=None,
        cache=False,
        optimize=False,
        workers=None,
        columns=False,
        **settings,
    ):
        """Run fresh trials. Overrides such as seed, history and trace are local to this call."""
        if grid is not None or settings:
            plan = self.grid(**grid) if grid is not None else self
            return replace(plan, **settings).run(
                backend=backend,
                replay=replay,
                cache=cache,
                optimize=optimize,
                workers=workers,
                columns=columns,
            )
        if backend == "rust":
            return self.compile(optimize=optimize).run(
                replay=replay, cache=cache, workers=workers, columns=columns
            )
        if optimize or workers is not None or columns:
            raise ValueError("optimize, workers and columns require backend='rust'")
        if backend != "python":
            raise ValueError("Expected python or rust backend")
        from .runner import run

        self.validate()
        return run(self, replay=replay, cache=cache)

    def compile(self, target="rust", *, optimize=False):
        """Use optimize=True for trusted plans to specialize the full trial loop."""
        from .compiler import SimulationCompiler

        self.validate()
        return SimulationCompiler(self, target=target, optimize=optimize)
