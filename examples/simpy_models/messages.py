"""Delayed delivery and independent FIFO inboxes for asynchronous consumers."""

import math
import random

from edsl.sharedstate import (
    Event,
    EventCalendar,
    StateType as T,
    append,
    arg,
    assign,
    choose,
    constant,
    field,
    state_field,
    when,
)

from ._plan import _plan


def message_times(seed=42, until=100):
    if type(until) not in (int, float) or not 0 < until < math.inf:
        raise ValueError("Expected a finite positive horizon")
    rng = random.Random(seed)
    times = []
    at = rng.randint(6, 10)
    while at < until:
        times.append(at)
        at += rng.randint(6, 10)
    return times


def message_pipe(times, *, service=(0,), latency=0, until=100):
    """One copy per receiver. A slow reader only delays its own FIFO."""
    times, service = list(times), list(service)
    if not times or not service:
        raise ValueError("Supply messages and at least one receiver")
    if any(
        type(t) not in (int, float) or not 0 <= t < math.inf
        for t in [latency, *service]
    ):
        raise ValueError("Use finite nonnegative latency and service times")
    c = EventCalendar([Event(at, "send", i) for i, at in enumerate(times)])
    sent = c.kind == "send"
    delivery = c.kind == "deliver"
    fields, views, effects = {}, {}, []
    schedule = [c.after(arg("latency"), "deliver", c.value, when=sent)]
    for i, delay in enumerate(service):
        inbox, reading, log = f"inbox_{i}", f"reading_{i}", f"received_{i}"
        fields[inbox] = state_field(T.sequence(), [])
        fields[reading] = state_field(T.boolean(), False)
        fields[log] = state_field(T.sequence(), [])
        views[inbox], views[log] = field(inbox), field(log)
        queue, busy = field(inbox), field(reading)
        ready = c.kind == f"ready_{i}"
        dequeue = ready & (queue.length() > 0)
        receive = (delivery & ~busy) | dequeue
        message = choose(delivery, c.value, queue.at(0))
        effects.extend(
            [
                when(delivery & busy, append(inbox, c.value)),
                when(dequeue, assign(inbox, queue.drop_first())),
                when(receive | ready, assign(reading, receive)),
                when(
                    receive,
                    append(
                        log,
                        dict(
                            message=message,
                            sent=constant("times").at(message),
                            time=c.now,
                        ),
                    ),
                ),
            ]
        )
        schedule.append(c.after(delay, f"ready_{i}", when=receive))
    return _plan(
        "MessagePipe",
        c,
        effects,
        schedule,
        fields=fields,
        views=views,
        constants={"times": [float(t) for t in times]},
        parameters={"latency": float(latency)},
        inputs={"latency": T.number(minimum=0)},
        until=until,
        max_events=(2 + len(service)) * len(times),
    )


def event_latency(latency=10):
    return message_pipe(range(5, 100, 5), latency=latency)


def process_communication():
    return message_pipe(message_times(), service=(4, 9))
