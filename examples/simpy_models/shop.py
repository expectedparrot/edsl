"""Production interrupted by breakdowns, with one preemptible repair worker."""

import math

from edsl.sharedstate import (
    Event,
    EventCalendar,
    InterruptibleTimer,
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


def breakdowns():
    """Overlapping requests and a second failure before the first repair."""
    return [(3, 0), (5, 1), (6, 0), (15, 2), (23, 1), (27, 0), (43, 2)]


def machine_shop(failures=None, *, periods=(10, 12, 9), upkeep=16, repair=4, until=60):
    """One recurring production task per machine and lower-priority upkeep."""
    failures = breakdowns() if failures is None else list(failures)
    if not periods or any(
        type(t) not in (int, float) or not 0 < t < math.inf
        for t in (*periods, upkeep, repair, until)
    ):
        raise ValueError("Supply positive finite work, repair and horizon times")
    if any(
        type(i) is not int
        or not 0 <= i < len(periods)
        or type(t) not in (int, float)
        or not 0 < t < math.inf
        for t, i in failures
    ):
        raise ValueError("A breakdown needs a positive time and a valid machine index")
    durations = {str(i): float(t) for i, t in enumerate(periods)}
    durations["upkeep"] = float(upkeep)
    payload = InterruptibleTimer.payload
    c = EventCalendar(
        [Event(0, "begin", payload(k)) for k in durations]
        + [Event(at, "failure", payload(str(i))) for at, i in failures]
    )
    work = InterruptibleTimer(c, "finish")
    key = work.key
    repairs = field("repairs")
    failed = (c.kind == "failure") & work.running(key)
    fixed = c.kind == "fixed"
    preempt = failed & (repairs.length() == 0)
    resume = fixed & (repairs.length() == 1)
    # The queue includes the current repair. Only the first failure
    # interrupts upkeep. Each following repair starts when its predecessor ends.
    next_repair = fixed & (repairs.length() > 1)
    effects = [
        when(failed, append("repairs", key)),
        when(fixed, assign("repairs", repairs.drop_first())),
        when(failed, append("breaks", dict(machine=key, time=c.now))),
        when(fixed, append("fixed", dict(machine=key, time=c.now))),
        when(preempt, append("interruptions", c.now)),
        when(work.fired, append("completed", dict(worker=key, time=c.now))),
    ]
    schedule = [
        work.pause(key, when=failed),
        work.pause("upkeep", when=preempt),
        work.start(
            key, constant("durations").get(key), when=(c.kind == "begin") | work.fired
        ),
        work.resume(key, when=fixed),
        work.resume("upkeep", when=resume),
        c.after(
            arg("repair"),
            "fixed",
            payload(choose(preempt, key, repairs.at(1))),
            when=preempt | next_repair,
        ),
    ]
    fields = {
        k: state_field(T.sequence(), [])
        for k in ("repairs", "breaks", "fixed", "interruptions", "completed")
    }
    # Each interruption can leave an obsolete completion in the calendar.
    bound = (
        sum(math.ceil(until / period) for period in durations.values())
        + len(durations)
        + 4 * len(failures)
    )
    return _plan(
        "Workshop",
        c,
        effects,
        schedule,
        fields={**work.fields, **fields},
        views={k: field(k) for k in fields},
        inputs={"repair": T.number(minimum=0)},
        parameters={"repair": float(repair)},
        constants={"durations": durations},
        max_events=bound,
        until=until,
    )
