"""Discrete events expressed entirely in the existing Machine language."""

from dataclasses import dataclass
import math
from typing import Any

from ..dsl import (
    Command,
    Expr,
    StateType,
    assign,
    choose,
    constant,
    field,
    reduce,
    state_field,
)


def _time(value):
    if type(value) not in (float, int) or not 0 <= value < math.inf:
        raise ValueError("Expected a finite nonnegative simulation time")
    return float(value)


@dataclass(frozen=True)
class Event:
    """An initial event at an absolute time. Smaller priorities run first."""

    at: float
    kind: str
    value: Any = 0
    priority: int = 1

    def __post_init__(self):
        _time(self.at)
        if not isinstance(self.kind, str) or not self.kind:
            raise ValueError("An event needs a nonempty kind")
        if type(self.priority) is not int:
            raise ValueError("An event priority must be an integer")


@dataclass(frozen=True)
class _Timeout:
    delay: Any
    kind: Any
    value: Any
    priority: int
    condition: Any


class EventCalendar:
    """Build one event transition per Simulation round, with stable FIFO ties.

    Include **calendar.constants and **calendar.fields in the machine.
    Use now, kind and value inside command expressions. Use last_time for
    reporting and finished() for the simulation's stopping condition.
    The resulting plan needs no Python callbacks or calendar interpreter.
    """

    def __init__(self, events, *, name="calendar"):
        if not isinstance(name, str) or not name.isidentifier():
            raise ValueError("Expected a calendar identifier")
        self.name = name
        rows = []
        for event in events:
            if not isinstance(event, Event):
                raise TypeError("Expected Event objects")
            rows.append(
                dict(
                    at=_time(event.at),
                    priority=event.priority,
                    kind=event.kind,
                    value=event.value,
                )
            )
        rows.sort(key=lambda row: (row["at"], row["priority"]))
        self.constants = {name: rows}
        self.fields = {
            name: state_field(StateType.sequence(StateType.map()), constant(name)),
            name + "_time": state_field(StateType.number(minimum=0), 0.0),
        }
        self.pending = field(name)
        self.last_time = field(name + "_time")
        current = self.pending.at(0)
        self.now = current.get("at")
        self.kind = current.get("kind")
        self.value = current.get("value")

    def finished(self, until=None):
        """Stop at exhaustion or before an event at or beyond the horizon."""
        done = self.pending.length() == 0
        if until is None:
            return done
        horizon = until if isinstance(until, Expr) else _time(until)
        return done | (self.now >= horizon)

    @staticmethod
    def after(delay, kind, value=0, *, priority=1, when=True):
        """Schedule a relative timeout, optionally conditional on this event."""
        if not isinstance(delay, Expr):
            delay = _time(delay)
        if not isinstance(kind, Expr) and (not isinstance(kind, str) or not kind):
            raise ValueError("An event needs a nonempty kind")
        if type(priority) is not int:
            raise ValueError("An event priority must be an integer")
        if not isinstance(when, (Expr, bool)):
            raise TypeError("Expected a Boolean condition")
        return _Timeout(delay, kind, value, priority, when)

    def command(self, effects=(), *, schedule=(), inputs=None):
        """Consume one event and schedule successors against the same snapshot.

        An empty queue or a negative active delay fails the command requirement
        before any user effects are committed.
        """
        effects = tuple(effects)
        if any(e.target in self.fields for e in effects):
            raise ValueError("Calendar fields are managed by the calendar")
        valid = self.pending.length() > 0
        remaining = self.pending.drop_first()
        for event in schedule:
            if not isinstance(event, _Timeout):
                raise TypeError("Use calendar.after() to schedule a successor")
            if isinstance(event.delay, Expr):
                valid = valid & choose(event.condition, event.delay >= 0, True)
            row = dict(
                at=self.now + event.delay,
                priority=event.priority,
                kind=event.kind,
                value=event.value,
            )
            remaining = remaining + choose(event.condition, [row], [])
        if schedule:
            remaining = reduce("sort_records", remaining, fields=["at", "priority"])
        return Command(
            inputs or {},
            effects
            + (assign(self.name + "_time", self.now), assign(self.name, remaining)),
            require=valid,
        )
