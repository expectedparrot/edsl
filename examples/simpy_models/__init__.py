"""Discrete-event examples. Only the separate reference runner imports SimPy."""

import math
import random
from dataclasses import dataclass

from edsl.sharedstate import (
    Call,
    Event,
    EventCalendar,
    Machine,
    Param,
    Simulation,
    StateType as T,
    View,
    append,
    arg,
    assign,
    choose,
    constant,
    expr,
    field,
    put,
    state_field,
    when,
)


def _plan(
    name,
    calendar,
    effects,
    schedule,
    *,
    fields,
    views,
    max_events,
    until=None,
    constants=None,
    capacity=None
):
    inputs = {} if capacity is None else {"capacity": T.integer(minimum=1)}
    machine = Machine(
        name=name,
        constants={**calendar.constants, **(constants or {})},
        fields={**calendar.fields, **fields},
        commands={
            "dispatch": calendar.command(effects, schedule=schedule, inputs=inputs)
        },
        view={
            **views,
            "last_time": calendar.last_time,
            "finished": calendar.finished(until),
        },
    )
    return Simulation(
        {"system": machine},
        [Call("system", "dispatch", {k: Param(k) for k in inputs})],
        max_rounds=max_events,
        parameters={} if capacity is None else {"capacity": capacity},
        until=View("system", "finished"),
        record={k: View("system", k) for k in (*views, "last_time")},
        history=False,
    )


def clocks(until=2.0):
    """Two periodic processes, as in the introduction on PyPI."""
    c = EventCalendar([Event(0, "fast", 0.5), Event(0, "slow", 1.0)])
    return _plan(
        "Clocks",
        c,
        [append("ticks", dict(time=c.now, clock=c.kind))],
        [c.after(c.value, c.kind, c.value)],
        fields={"ticks": state_field(T.sequence(), [])},
        views={"ticks": field("ticks")},
        max_events=10000,
        until=until,
    )


@dataclass(frozen=True)
class Job:
    arrival: float
    service: float
    patience: float | None = None

    def __post_init__(self):
        for n in (
            self.arrival,
            self.service,
            *(() if self.patience is None else (self.patience,)),
        ):
            if type(n) not in (int, float) or not 0 <= n < math.inf:
                raise ValueError("Times must be finite and nonnegative")
        if self.service == 0:
            raise ValueError("Expected a positive service duration")


def carwash_jobs():
    """Use the arrival times shown in SimPy's carwash walkthrough."""
    return [Job(t, 5) for t in (0, 0, 0, 0, 5, 10, 16)]


def bank_jobs(n=5, seed=42):
    """Draw inputs once per customer, independently of service decisions."""
    rng = random.Random(seed)
    time = 0.0
    jobs = []
    for i in range(n):
        if i:
            time += rng.expovariate(1 / 10)
        jobs.append(Job(time, rng.expovariate(1 / 12), rng.uniform(1, 3)))
    return jobs


def service_queue(jobs, *, capacity=1, until=None):
    """Non-preemptive FIFO resource with optional timeouts and a capacity grid."""
    jobs = list(jobs)
    if not jobs or type(capacity) is not int or capacity < 1:
        raise ValueError("Expected jobs and a positive integer capacity")
    c = EventCalendar([Event(j.arrival, "arrival", i) for i, j in enumerate(jobs)])
    # Request completion and resuming a process waiting on an AnyOf
    # condition are separate events, even though no simulated time passes.
    waiting = field("waiting")
    busy = field("busy")
    i = c.value
    arrives = c.kind == "arrival"
    finishes = c.kind == "finish"
    expires = c.kind == "deadline"
    immediate = arrives & (busy < arg("capacity"))
    enqueue = arrives & ~immediate
    transfer = (c.kind == "release") & (waiting.length() > 0) & (busy < arg("capacity"))
    reserve = immediate | transfer
    recipient = choose(immediate, i, waiting.at(0))
    patience = constant("patience").at(i)
    key = expr("concat", i)
    grant = (c.kind == "grant") & ~field("expired").contains(key)
    starts = (grant & (patience < 0)) | (c.kind == "resume")
    # A timeout scheduled before a successful transfer can still fire. It
    # has no effect unless the customer is still in line.
    in_line = waiting.removed(i).length() < waiting.length()
    timeout = expires & in_line
    # A release can reserve this customer's slot between the deadline and
    # its callback. In that case cancellation must release the slot again.
    abandon = c.kind == "cancel"
    free = finishes | (abandon & ~in_line)
    log = ("arrivals", "starts", "finishes", "abandoned")
    effects = [
        when(enqueue, append("waiting", i)),
        when(transfer, assign("waiting", waiting.drop_first())),
        when(timeout, put("expired", key, True)),
        when(abandon, assign("waiting", waiting.removed(i))),
        when(reserve, assign("busy", busy + 1)),
        when(free, assign("busy", busy - 1)),
    ]
    for key, condition in zip(log, (arrives, starts, finishes, abandon)):
        effects.append(when(condition, append(key, dict(job=i, time=c.now))))
    schedule = [
        c.after(0, "grant", recipient, when=reserve),
        c.after(0, "resume", i, when=grant & (patience >= 0)),
        c.after(0, "release", i, when=finishes | abandon),
        c.after(0, "cancel", i, when=timeout),
        c.after(constant("durations").at(i), "finish", i, when=starts),
        c.after(patience, "deadline", i, when=arrives & (patience >= 0)),
    ]
    fields = {k: state_field(T.sequence(), []) for k in (*log, "waiting")}
    fields["busy"] = state_field(T.integer(minimum=0), 0)
    return _plan(
        "Service",
        c,
        effects,
        schedule,
        fields={**fields, "expired": state_field(T.map(), {})},
        views={k: field(k) for k in fields},
        constants=dict(
            durations=[float(j.service) for j in jobs],
            patience=[-1.0 if j.patience is None else float(j.patience) for j in jobs],
        ),
        max_events=6 * len(jobs),
        until=until,
        capacity=capacity,
    )


def carwash(capacity=2):
    return service_queue(carwash_jobs(), capacity=capacity, until=20)


def bank_renege(capacity=1, seed=42):
    return service_queue(bank_jobs(seed=seed), capacity=capacity)


def fuel_requests(seed=42, until=1000):
    """The source draws its next delay before the newly spawned car draws fuel."""
    if type(until) not in (int, float) or not 0 < until < math.inf:
        raise ValueError("Expected a finite positive horizon")
    rng = random.Random(seed)
    at = rng.randint(30, 300)
    cars = []
    while at < until:
        interval = rng.randint(30, 300)
        cars.append((at, 50 - rng.randint(5, 25)))
        at += interval
    return cars


def gas_station(cars=None, *, capacity=2, until=1000):
    """Pumps and a shared tank. A truck arrives 300 seconds after a low reading."""
    if type(capacity) is not int or capacity < 1:
        raise ValueError("Expected a positive number of pumps")
    cars = fuel_requests(until=until) if cars is None else list(cars)
    if not cars or any(type(n) is not int or not 1 <= n <= 200 for _, n in cars):
        raise ValueError("Supply at least one request for 1 to 200 liters")
    c = EventCalendar(
        [Event(0, "inspect")]
        + [Event(at, "arrival", i) for i, (at, _) in enumerate(cars)]
    )
    waiting, busy, fuel = field("waiting"), field("busy"), field("fuel")
    arrival, finish = c.kind == "arrival", c.kind == "finish"
    inspect, delivery = c.kind == "inspect", c.kind == "delivery"
    dispatch = c.kind == "dispatch"
    order = inspect & (fuel < 50)
    i = waiting.at(0)
    liters = constant("liters").at(i)
    # With identical pumps and FIFO fuel requests no car can pass a car
    # blocked on fuel. A zero-delay event tries the next eligible car.
    start = (
        dispatch & (waiting.length() > 0) & (busy < arg("capacity")) & (liters <= fuel)
    )
    effects = [
        when(arrival, append("waiting", c.value)),
        when(start, assign("waiting", waiting.drop_first())),
        when(start, assign("fuel", fuel - liters)),
        when(start, assign("busy", busy + 1)),
        when(start, append("starts", dict(time=c.now, job=i))),
        when(finish, append("finishes", dict(time=c.now, job=c.value))),
        when(finish, assign("busy", busy - 1)),
        when(order, append("orders", c.now)),
        when(
            delivery,
            append("deliveries", dict(time=c.now, liters=constant("tank") - fuel)),
        ),
        when(delivery, assign("fuel", 200)),
    ]
    schedule = [
        c.after(10, "inspect", when=(inspect & ~order) | delivery),
        c.after(300, "delivery", when=order),
        c.after(liters / 2.0, "finish", i, when=start),
        c.after(0, "dispatch", when=arrival | delivery | finish | start),
    ]
    fields = {
        k: state_field(T.sequence(), [])
        for k in ("waiting", "orders", "deliveries", "starts", "finishes")
    }
    fields["busy"] = state_field(T.integer(minimum=0), 0)
    fields["fuel"] = state_field(T.integer(minimum=0, maximum=200), 200)
    return _plan(
        "Station",
        c,
        effects,
        schedule,
        fields=fields,
        views={k: field(k) for k in fields},
        constants={"tank": 200, "liters": [n for _, n in cars]},
        capacity=capacity,
        max_events=math.ceil(until / 10) + 5 * len(cars) + 1,
        until=until,
    )
