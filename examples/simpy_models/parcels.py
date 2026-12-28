"""Compose bounded storage, priority service and nested event waits."""

from edsl.sharedstate import (
    AllOf,
    AnyOf,
    Event,
    EventCalendar,
    EventCondition,
    Resource,
    Store,
    StateType as T,
    append,
    arg,
    constant,
    field,
    state_field,
    when,
)

from ._plan import _plan


ARRIVALS = (0, 0, 0, 1, 2)
PICKUPS = (2, 2, 3, 4, 8)
DURATIONS = (4, 2, 1, 3, 1)
PRIORITIES = (1, 2, 0, 1, 2)


def parcel_line(*, slots=1, servers=1, deadline=8):
    """Wait for parcels 0 and 1, or the cutoff. Other work continues."""
    events = [Event(t, "send", i) for i, t in enumerate(ARRIVALS)]
    events += [Event(t, "collect", i) for i, t in enumerate(PICKUPS)]
    c = EventCalendar([*events, Event(deadline, "deadline", -1)])
    belt = Store(c, "belt", capacity=arg("slots"))
    desk = Resource(c, "desk", capacity=arg("servers"))
    packed = c.kind == "packed"
    gate = EventCondition(
        c,
        "dispatch",
        AnyOf(AllOf("first", "second"), "deadline"),
        matches={"first": packed & (c.value == 0), "second": packed & (c.value == 1)},
    )
    logs = ("accepted", "collected", "starts", "finishes", "dispatches")
    effects = [
        when(belt.accepted, append("accepted", dict(time=c.now, parcel=c.value))),
        when(
            belt.received,
            append("collected", dict(time=c.now, reader=c.value, parcel=belt.item)),
        ),
        when(desk.granted, append("starts", dict(time=c.now, parcel=c.value))),
        when(packed, append("finishes", dict(time=c.now, parcel=c.value))),
        when(gate.fired, append("dispatches", dict(time=c.now, events=gate.events))),
    ]
    schedule = [
        belt.handle(put="send", get="collect"),
        c.after(0, "request", belt.item, when=belt.received),
        desk.handle(
            request="request",
            release="finish",
            priority=constant("priorities").at(c.value),
        ),
        c.after(
            constant("durations").at(c.value), "finish", c.value, when=desk.granted
        ),
        c.after(0, "packed", c.value, when=c.kind == "finish"),
        gate.handle(),
    ]
    return _plan(
        "Parcels",
        c,
        effects,
        schedule,
        fields={
            **belt.fields,
            **desk.fields,
            **gate.fields,
            **{k: state_field(T.sequence(), []) for k in logs},
        },
        views={
            **{k: field(k) for k in logs},
            "contents": belt.items,
            "pending": belt.put_queue,
            "readers": belt.get_queue,
            "users": desk.users,
            "waiting": desk.waiting,
            "signals": gate.values,
        },
        constants={"priorities": PRIORITIES, "durations": DURATIONS},
        parameters={"slots": slots, "servers": servers},
        inputs={"slots": T.integer(minimum=1), "servers": T.integer(minimum=1)},
        max_events=10 * len(ARRIVALS) + 3,
    )
