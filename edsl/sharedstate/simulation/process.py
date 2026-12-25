"""Expand finite process descriptions into portable event-calendar machines."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from functools import reduce
from operator import or_

from ..choice import ChoiceModel
from ..dsl import (
    Machine,
    StateType as T,
    append,
    arg,
    choose,
    constant,
    current,
    expr,
    field,
    splitmix_integer,
    map_sequence,
    local,
    put,
    state_field,
    when,
)
from .calendar import Event, EventCalendar, _time
from .event_resources import Resource, _check_name
from .plan import Call, Param, View


@dataclass(frozen=True)
class _IntegerDelay:
    low: int
    high: int


@dataclass(frozen=True)
class _Decision:
    alternatives: str
    model: ChoiceModel
    save_as: str


@dataclass(frozen=True)
class _Step:
    op: str
    value: str | float | _IntegerDelay | _Decision | None = None
    timeout: str | float | None = None
    priority: str | int = 0
    outcome: str = "timeout"


@dataclass(frozen=True)
class Process:
    """A finite, immutable sequence of waits and resource operations.

    Numeric arguments are literals. Strings in numeric positions name
    population columns. Each method returns a new definition. Simulation
    lowers the entire population to ordinary Machine data at construction.
    """

    name: str
    _steps: tuple[_Step, ...] = ()

    def __post_init__(self):
        _check_name(self.name)

    def _add(self, step):
        if self._steps and self._steps[-1].op == "finish":
            raise ValueError("Cannot add a step after finish()")
        return replace(self, _steps=(*self._steps, step))

    def wait_until(self, at):
        """Resume at an absolute time, immediately if it has passed."""
        return self._add(_Step("until", at))

    @staticmethod
    def randint(low: int, high: int):
        """An inclusive integer duration sampled per actor, step and trial seed."""
        if (
            type(low) is not int
            or type(high) is not int
            or not 0 <= low <= high <= 2**53
        ):
            raise ValueError("Expected 0 <= low <= high <= 2**53 for integer durations")
        return _IntegerDelay(low, high)

    def wait(self, duration):
        """Delay by a nonnegative duration."""
        return self._add(_Step("wait", duration))

    def choose(self, alternatives: str, *, model: ChoiceModel, save_as: str):
        """Draw from a population column of alternatives at this step.

        The result column contains process, job, time and choice for actors
        reaching this step. Earlier timeouts produce no decision.
        """
        if not isinstance(alternatives, str) or not alternatives:
            raise ValueError("Expected a population column of alternatives")
        if not isinstance(model, ChoiceModel):
            raise TypeError("Expected a ChoiceModel")
        _check_name(save_as)
        return self._add(_Step("choose", _Decision(alternatives, model, save_as)))

    def request(self, resource, *, timeout=None, priority=0):
        """Wait for a slot. A timed-out request ends this actor's process."""
        _check_name(resource)
        return self._add(_Step("request", resource, timeout, priority))

    def on_timeout(self, outcome):
        """Name the terminal outcome of the preceding timed request."""
        if (
            not self._steps
            or self._steps[-1].op != "request"
            or self._steps[-1].timeout is None
        ):
            raise ValueError("on_timeout() must follow a timed request")
        if not isinstance(outcome, str) or not outcome:
            raise ValueError("Expected a nonempty timeout outcome")
        return replace(
            self, _steps=(*self._steps[:-1], replace(self._steps[-1], outcome=outcome))
        )

    def release(self, resource):
        _check_name(resource)
        return self._add(_Step("release", resource))

    def finish(self):
        return self._add(_Step("finish"))


def _column(row, spec):
    if not isinstance(spec, str):
        return spec
    if spec not in row:
        raise ValueError(f"Missing population column {spec!r}")
    return row[spec]


def _operations(process, row):
    """Attach a wait to its continuation, preserving consecutive suspensions."""
    delay, absolute = None, False
    for step in process._steps:
        if step.op in ("wait", "until"):
            value = _column(row, step.value)
            if delay is not None:
                yield _Step("wake"), delay, absolute
            elif step is process._steps[0] and isinstance(value, _IntegerDelay):
                # Even the initial draw must happen in the trial, after seeding.
                yield _Step("wake"), 0.0, False
            absolute = step.op == "until"
            delay = (
                value
                if isinstance(value, _IntegerDelay) and not absolute
                else _time(value)
            )
        else:
            yield step, delay if delay is not None else 0.0, absolute
            delay, absolute = None, False


def _instructions(process, group, job, row, table, resources, decisions):
    """Precompute one record per suspension point, never a simulated outcome.

    The calendar payload is a table index. Both request and release carry
    the *request* index so a stale deadline cannot affect the next visit.
    """
    if not isinstance(row, Mapping):
        raise ValueError("Expected a mapping for each population member")
    first = len(table)
    held = {}
    for step, delay, absolute in _operations(process, row):
        op, value = step.op, step.value
        token = len(table)
        priority, patience = 0, -1.0
        resource = ""
        if op == "choose":
            kind = f"choose.{group}.{value.save_as}"
            _, sets = decisions.setdefault(kind, (value, []))
            if len(sets) != job:
                raise ValueError(f"Repeated choice name {value.save_as!r} in {group}")
            sets.append(value.model.prepare(_column(row, value.alternatives)))
        elif op in ("request", "release"):
            if value not in resources:
                raise ValueError(f"Undeclared resource {value!r}")
            resource = value
            kind = f"{value}.{op}"
            if op == "request":
                if value in held:
                    raise ValueError(f"Already holding {value!r}")
                if held and step.timeout is not None:
                    raise ValueError("Release held resources before a timed request")
                held[value] = token
                priority = _column(row, step.priority)
                if type(priority) is not int:
                    raise ValueError("Expected an integer request priority")
                timeout = _column(row, step.timeout)
                if timeout is not None:
                    patience = _time(timeout)
            else:
                if value not in held:
                    raise ValueError(
                        f"Release without a matching request for {value!r}"
                    )
                token = held.pop(value)
                table[token]["after"] = len(table) + 1
        else:
            kind = op
        table.append(
            dict(
                group=group,
                job=job,
                kind=kind,
                token=token,
                delay=delay,
                absolute=absolute,
                resource=resource,
                priority=priority,
                patience=patience,
                outcome=step.outcome,
                after=0,
                first=len(table) == first,
            )
        )
    if held:
        raise ValueError(f"Unreleased resources at finish(): {sorted(held)}")
    head = table[first]
    return Event(head["delay"], head["kind"], first)


def _population(processes, population):
    if not isinstance(processes, dict) or not processes:
        raise ValueError("Expected named process definitions")
    if not isinstance(population, Mapping):
        if len(processes) != 1:
            raise ValueError("Supply one population per named process")
        population = {next(iter(processes)): population}
    if population.keys() != processes.keys():
        raise ValueError("Population names must match process names")
    for group, process in processes.items():
        _check_name(group)
        if (
            not isinstance(process, Process)
            or not process._steps
            or process._steps[-1].op != "finish"
        ):
            raise ValueError(f"{group}: expected a Process ending in finish()")
        members = population[group]
        if members is None or isinstance(members, (str, bytes, Mapping)):
            raise ValueError(f"{group}: expected a population of records")
        members = list(members)
        if not members:
            raise ValueError(f"{group}: population must not be empty")
        for i, row in enumerate(members):
            yield process, group, i, row


def lower_processes(processes, resources, population, until):
    resources = {} if resources is None else resources
    if not isinstance(resources, dict):
        raise ValueError("Expected named resources")
    parameters, inputs, capacities = {}, {}, {}
    for name, spec in resources.items():
        _check_name(name)
        if (
            not isinstance(spec, Resource)
            or spec.calendar is not None
            or spec.preemptive
        ):
            raise ValueError(
                "Use unbound non-preemptive Resource(capacity=...) definitions"
            )
        key = spec.parameter or name + "s"
        if key in parameters:
            raise ValueError(f"Duplicate capacity parameter {key!r}")
        parameters[key] = spec.capacity
        inputs[key] = T.integer(minimum=1)
        capacities[name] = arg(key)

    table = []
    decisions = {}
    arrivals = [
        _instructions(proc, group, i, row, table, resources, decisions)
        for proc, group, i, row in _population(processes, population)
    ]
    c = EventCalendar(arrivals)
    constants = {
        **c.constants,
        "process_names": {group: proc.name for group, proc in processes.items()},
        "instructions": table,
    }
    draws = [row["delay"] for row in table]
    if any(isinstance(d, _IntegerDelay) for d in draws):
        constants["draws"] = [
            (
                dict(low=d.low, high=d.high + 1)
                if isinstance(d, _IntegerDelay)
                else dict(low=0, high=0)
            )
            for d in draws
        ]
        for row in table:
            if isinstance(row["delay"], _IntegerDelay):
                row["delay"] = 0.0
    instructions = constant("instructions")
    info = instructions.at(c.value)
    token = expr("concat", c.value)
    fields = dict(c.fields)
    views = {}
    effects = []
    schedule = []
    actor = dict(process=info.get("group"), job=info.get("job"), time=c.now)
    visit = dict(**actor, resource=info.get("resource"))

    def log(name, condition, entry):
        fields[name] = state_field(T.sequence(), [])
        views[name] = field(name)
        effects.append(when(condition, append(name, entry)))

    log("arrivals", info.get("first") & (c.kind == info.get("kind")), actor)
    log("completed", c.kind == "finish", actor)
    advance = c.kind == "wake"
    next_index = c.value + 1
    if resources:

        def is_event(suffix):
            return reduce(or_, (c.kind == name + "." + suffix for name in resources))

        request, grant, release = map(is_event, ("request", "granted", "release"))
        resolve = c.kind == "resolve"
        deadline = c.kind == "deadline"
        timed = info.get("patience") >= 0
        fields["grants"] = state_field(T.map(), {})
        fields["signalled"] = state_field(T.map(), {})
        # A timed request races two callbacks. Resolve at zero delay so that
        # an already queued grant at the same timestamp can still win.
        first = (deadline | (grant & timed)) & ~field("signalled").contains(token)
        success = field("grants").contains(token)
        abandon = resolve & ~success
        start = (grant & ~timed) | (resolve & success)
        effects.extend(
            [
                when(grant, put("grants", token, True)),
                when(first, put("signalled", token, True)),
            ]
        )
        for name, capacity in capacities.items():
            pool = Resource(c, name, capacity=capacity)
            fields.update(pool.fields)
            schedule.append(
                pool.handle(
                    request=name + ".request",
                    release=name + ".release",
                    priority=info.get("priority"),
                    cancel=abandon & (info.get("resource") == name),
                    release_on_cancel=True,
                )
            )
            for label, ids in (("waiting", pool.waiting), ("users", pool.users)):
                member = instructions.at(local("id"))
                views[name + "_" + label] = map_sequence(
                    ids,
                    item="id",
                    value_expr=dict(process=member.get("group"), job=member.get("job")),
                )
        log("requests", request, visit)
        log("starts", start, visit)
        log("releases", release, visit)
        log("abandoned", abandon, dict(**visit, outcome=info.get("outcome")))
        schedule.extend(
            [
                c.after(
                    info.get("patience"), "deadline", c.value, when=request & timed
                ),
                c.after(0, "resolve", c.value, when=first),
            ]
        )
        advance = advance | start | release
        next_index = choose(release, info.get("after"), next_index)

    reserved = fields.keys() | views.keys() | {"done", "last_time"}
    for i, (kind, (decision, sets)) in enumerate(decisions.items()):
        name = decision.save_as
        if name in reserved:
            raise ValueError(f"Reserved choice result name {name!r}")
        # Store only the input attributes. Evaluate the rule when the event
        # fires, with a stream independent of queue order and staffing.
        table_name = f"alternatives_{i}"
        constants[table_name] = sets
        alternatives = constant(table_name).at(info.get("job")) if any(sets) else []
        selected = decision.model._process_choice(
            alternatives,
            actor=expr("concat", info.get("group"), ":", info.get("job")),
            key=expr("concat", kind, ":", info.get("job")),
        )
        deciding = c.kind == kind
        log(name, deciding, dict(**actor, choice=selected))
        advance = advance | deciding

    successor = instructions.at(next_index)
    delta = successor.get("delay") - c.now
    delay = choose(
        successor.get("absolute"), choose(delta > 0, delta, 0.0), successor.get("delay")
    )
    if "draws" in constants:
        draw = constant("draws").at(next_index)
        # Key by a stable instruction, never the order of resource grants.
        sample = splitmix_integer(
            current("seed"),
            draw.get("low"),
            draw.get("high"),
            scope="process.wait",
            key=expr("concat", next_index),
        )
        delay = choose(draw.get("high") > 0, sample, delay)
    schedule.append(
        c.after(delay, successor.get("kind"), successor.get("token"), when=advance)
    )
    views["last_time"] = c.last_time
    machine = Machine(
        "Processes",
        constants,
        fields,
        {"dispatch": c.command(effects, schedule=schedule, inputs=inputs)},
        {**views, "done": c.finished(until)},
    )
    return dict(
        machines={"system": machine},
        schedule=[Call("system", "dispatch", {k: Param(k) for k in inputs})],
        parameters=parameters,
        record={k: View("system", k) for k in views},
        until=View("system", "done"),
        max_rounds=6 * len(table),
    )
