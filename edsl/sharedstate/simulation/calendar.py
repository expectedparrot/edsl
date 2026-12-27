"""Discrete events expressed entirely in the existing Machine language."""

from dataclasses import dataclass
import math
from typing import Any

from ..dsl import (
    Command,
    Effect,
    Expr,
    StateType,
    assign,
    choose,
    constant,
    field,
    put,
    reduce,
    state_field,
    when as conditional,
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


@dataclass(frozen=True)
class _CalendarAction:
    calendar: "EventCalendar"
    effects: tuple[Effect, ...]
    timeouts: tuple[_Timeout, ...] = ()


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
        return _Timeout(delay, kind, value, priority, _enabled(when))

    def command(self, effects=(), *, schedule=(), inputs=None):
        """Consume one event and schedule successors against the same snapshot.

        The schedule accepts timeouts, timer actions and event handlers.
        An empty queue or a negative active delay fails the command requirement
        before any user effects are committed.
        """
        managed = []
        timeouts = []
        for event in schedule:
            if isinstance(event, _CalendarAction):
                if event.calendar is not self:
                    raise ValueError("Action belongs to another calendar")
                managed.extend(event.effects)
                timeouts.extend(event.timeouts)
            elif isinstance(event, _Timeout):
                timeouts.append(event)
            else:
                raise TypeError("Expected a calendar timeout or action")
        # All expressions see the same snapshot. Define the layouts of empty
        # helper collections before compiling user projections of their items.
        effects = (*managed, *effects)
        if any(e.target in self.fields for e in effects):
            raise ValueError("Calendar fields are managed by the calendar")
        valid = self.pending.length() > 0
        remaining = self.pending.drop_first()
        for event in timeouts:
            if isinstance(event.delay, Expr):
                valid = valid & choose(event.condition, event.delay >= 0, True)
            row = dict(
                at=self.now + event.delay,
                priority=event.priority,
                kind=event.kind,
                value=event.value,
            )
            remaining = remaining + choose(event.condition, [row], [])
        if timeouts:
            remaining = reduce("sort_records", remaining, fields=["at", "priority"])
        return Command(
            inputs or {},
            effects
            + (assign(self.name + "_time", self.now), assign(self.name, remaining)),
            require=valid,
        )


def _enabled(condition, guard=None):
    if not isinstance(condition, (bool, Expr)):
        raise TypeError("Expected a Boolean condition")
    if guard is None or condition is False:
        return condition
    return guard if condition is True else condition & guard


def _timer_key(key):
    if not isinstance(key, (str, Expr)):
        raise TypeError("Timer keys must be text")
    return key


class InterruptibleTimer:
    """Independent timers with text keys, expressed as ordinary machine fields.

    Merge timer.fields into the machine and place actions in calendar.command's
    schedule. Use payload(key) for other events to keep a uniform value layout.
    Reserve the timer name as its completion kind. On fired, either stop the
    timer or start its next interval. Enable at most one action per key per
    dispatch. An obsolete timeout consumes a round but cannot fire the timer.
    """

    def __init__(self, calendar: EventCalendar, name: str):
        if not isinstance(name, str) or not name.isidentifier():
            raise ValueError("Expected a timer identifier")
        self.calendar = calendar
        self.name = name
        self.fields = {
            name + suffix: state_field(StateType.map(), {})
            for suffix in ("_due", "_left", "_version")
        }
        self._due = field(name + "_due")
        self._left = field(name + "_left")
        self._version = field(name + "_version")
        self.key = calendar.value.get("key")
        self.fired = (
            (calendar.kind == name)
            & (self._due.get(self.key, -1.0) == calendar.now)
            & (calendar.value.get("version") == self._version.get(self.key, 0))
        )

    @staticmethod
    def payload(key):
        """Value for an external event referring to this key."""
        return dict(key=_timer_key(key), version=0)

    def running(self, key):
        return self._due.get(_timer_key(key), -1.0) >= 0

    def paused(self, key):
        return self._left.get(_timer_key(key), -1.0) >= 0

    def remaining(self, key):
        """Time left in a running or paused interval. Stopped timers return zero."""
        return choose(
            self.running(key),
            self._due.get(key, -1.0) - self.calendar.now,
            choose(self.paused(key), self._left.get(key, 0.0), 0.0),
        )

    def start(self, key, delay, *, when=True):
        """Start or replace an interval. Only its latest version can fire."""
        if not isinstance(delay, Expr):
            delay = _time(delay)
        version = self._version.get(key, 0) + 1
        event = self.calendar.after(
            delay, self.name, dict(key=_timer_key(key), version=version), when=when
        )
        return _CalendarAction(
            self.calendar,
            (
                conditional(when, put(self.name + "_version", key, version)),
                conditional(
                    when, put(self.name + "_due", key, self.calendar.now + delay)
                ),
                conditional(when, put(self.name + "_left", key, -1.0)),
            ),
            (event,),
        )

    def pause(self, key, *, when=True):
        """Save unfinished work. Repeated pauses have no effect."""
        active = _enabled(when, self.running(key))
        return _CalendarAction(
            self.calendar,
            (
                conditional(
                    active,
                    put(
                        self.name + "_left",
                        key,
                        self._due.get(key, -1.0) - self.calendar.now,
                    ),
                ),
                conditional(active, put(self.name + "_due", key, -1.0)),
            ),
        )

    def resume(self, key, *, when=True):
        """Resume a paused interval, including one with zero time left."""
        return self.start(
            key, self._left.get(key, 0.0), when=_enabled(when, self.paused(key))
        )

    def stop(self, key, *, when=True):
        """Discard any remaining work and invalidate the scheduled completion."""
        return _CalendarAction(
            self.calendar,
            tuple(
                conditional(
                    _enabled(when), put(self.name + suffix, _timer_key(key), -1.0)
                )
                for suffix in ("_due", "_left")
            ),
        )
