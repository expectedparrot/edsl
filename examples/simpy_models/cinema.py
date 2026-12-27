"""A FIFO counter with a shared sold-out notification per movie."""

import math
import random
from dataclasses import dataclass

from edsl.sharedstate import (
    Event,
    EventCalendar,
    StateType as T,
    append,
    assign,
    choose,
    constant,
    field,
    filter_items,
    local,
    map_sequence,
    put,
    state_field,
    when,
)

from ._plan import _plan


@dataclass(frozen=True)
class TicketRequest:
    at: float
    movie: str
    count: int


def ticket_requests(seed=42, until=120):
    if type(until) not in (int, float) or not 0 < until < math.inf:
        raise ValueError("Expected a finite positive horizon")
    rng = random.Random(seed)
    requests = []
    at = rng.expovariate(2)
    while at < until:
        requests.append(
            TicketRequest(at, rng.choice(("A", "B", "C")), rng.randint(1, 6))
        )
        at += rng.expovariate(2)
    return requests


def movie_renege(requests=None, *, tickets=50, until=120):
    """Reserve at service start. A sale leaving fewer than two closes that film."""
    requests = ticket_requests(until=until) if requests is None else list(requests)
    if not requests or type(tickets) is not int or tickets < 1:
        raise ValueError("Supply customers and a positive ticket count")
    if any(
        not isinstance(r.movie, str)
        or not r.movie
        or type(r.count) is not int
        or r.count < 1
        for r in requests
    ):
        raise ValueError("A request needs a movie and a positive number of tickets")
    c = EventCalendar([Event(r.at, "arrival", i) for i, r in enumerate(requests)])
    queue, busy, stock = field("waiting"), field("busy"), field("stock")
    movies = constant("movies")
    arrive = (c.kind == "arrival") & (stock.get(movies.at(c.value)) > 0)
    start = (c.kind == "serve") & ~busy & (queue.length() > 0)
    release = c.kind == "release"
    customer = queue.at(0)
    movie = movies.at(customer)
    left = stock.get(movie) - constant("counts").at(customer)
    success = left >= 0
    sold = start & success & (left < 2)
    # Everyone waiting on this film sees the same signal. The buyer already
    # holds the counter, so only the tail participates in the cancellation.
    same = movies.at(local("id")) == movie
    tail = queue.drop_first()
    cancelled = filter_items(tail, item="id", predicate=same)
    others = filter_items(tail, item="id", predicate=~same)
    departures = map_sequence(
        cancelled, item="id", value_expr=dict(time=c.now, customer=local("id"))
    )
    effects = [
        when(arrive, append("waiting", c.value)),
        when(start, assign("waiting", choose(sold, others, tail))),
        when(start, assign("busy", True)),
        when(release, assign("busy", False)),
        when(
            start,
            append("attempts", dict(time=c.now, customer=customer, success=success)),
        ),
        when(start & success, put("stock", movie, choose(left < 2, 0, left))),
        when(sold, append("sold_out", dict(time=c.now, movie=movie))),
        when(sold, assign("reneged", field("reneged") + departures)),
    ]
    schedule = [
        c.after(0, "serve", when=(arrive & ~busy) | release),
        c.after(choose(success, 1.0, 0.5), "release", when=start),
    ]
    fields = {
        k: state_field(T.sequence(), [])
        for k in ("waiting", "attempts", "sold_out", "reneged")
    }
    fields["busy"] = state_field(T.boolean(), False)
    fields["stock"] = state_field(T.map(), {r.movie: tickets for r in requests})
    return _plan(
        "Cinema",
        c,
        effects,
        schedule,
        fields=fields,
        views={k: field(k) for k in fields},
        constants={
            "movies": [r.movie for r in requests],
            "counts": [r.count for r in requests],
        },
        max_events=4 * len(requests),
        until=until,
    )
