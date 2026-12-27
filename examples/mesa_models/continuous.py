"""Continuous space and exact piecewise kinematics."""

import math
from random import Random

from edsl.sharedstate import (
    Call,
    Command,
    Sweep,
    View,
    arg,
    assign,
    choose,
    constant,
    current_value,
    expr,
    field,
    local,
    put,
)
from edsl.sharedstate import (
    StateType as T,
)

from .common import bind, each, ids, select, shuffled, total, world


def wrap(x, size):
    return x - expr("floor", x / size) * size


def _shortest(x, size):
    return choose(x >= size / 2, x - size, choose(x <= -size / 2, x + size, x))


def boid_flockers(
    population_size=100,
    width=100,
    height=100,
    speed=1.0,
    vision=10.0,
    separation=2.0,
    cohere=0.03,
    separate=0.015,
    match=0.05,
    *,
    seed=1,
    rounds=10,
    initial=None
):
    if min(width, height, population_size) <= 0:
        raise ValueError("Expected positive dimensions and population")
    rng = Random(seed)
    keys = ids(population_size)
    if initial is None:
        initial = []
        for _ in keys:
            dx, dy = rng.uniform(-1, 1), rng.uniform(-1, 1)
            norm = math.hypot(dx, dy)
            initial.append(
                dict(
                    x=rng.random() * width,
                    y=rng.random() * height,
                    dx=dx / norm if norm else 1.0,
                    dy=dy / norm if norm else 0.0,
                )
            )
    flock = field("flock")
    me, other = local("me"), local("other")
    offset = bind(
        dict(
            x=_shortest(other.get("x") - me.get("x"), width),
            y=_shortest(other.get("y") - me.get("y"), height),
            dx=other.get("dx"),
            dy=other.get("dy"),
        ),
        other=flock.indexed_get(local("j")),
    )
    neighbor = local("neighbor")
    distance = neighbor.get("x") * neighbor.get("x") + neighbor.get("y") * neighbor.get(
        "y"
    )
    nearby = local("nearby")

    def change(axis):
        delta = neighbor.get(axis)
        component = each(
            nearby,
            "neighbor",
            delta * cohere
            - choose(distance < separation**2, delta * separate, 0.0)
            + neighbor.get("d" + axis) * match,
        )
        return me.get("d" + axis) + choose(
            nearby.length() > 0, total(component) / nearby.length(), 0.0
        )

    u, v, n = local("u"), local("v"), local("norm")
    action = bind(
        dict(
            x=wrap(me.get("x") + u / n * speed, width),
            y=wrap(me.get("y") + v / n * speed, height),
            dx=u / n,
            dy=v / n,
        ),
        me=flock.indexed_get(arg("id")),
        offsets=each(constant("ids").removed(arg("id")), "j", offset),
        nearby=select(local("offsets"), "neighbor", distance <= vision**2),
        u=change("x"),
        v=change("y"),
        norm=choose(nearby.length() == 0, 1.0, expr("sqrt", u * u + v * v)),
    )

    def component(k):
        return total(each(flock.values(), "b", local("b").get(k)))

    return world(
        "Flock",
        dict(flock=dict(zip(keys, initial, strict=True))),
        {"fly": Command({"id": T.text()}, (put("flock", arg("id"), action),))},
        dict(
            flock=flock, average_heading=expr("atan2", component("dy"), component("dx"))
        ),
        [Sweep("world", "fly", View("world", "order"))],
        rounds,
        seed,
        constants=dict(ids=keys),
        extra_views={"order": shuffled(constant("ids"), "turn")},
    )


def tram_model(
    n_stations=20,
    station_spacing=200.0,
    cruise_speed=15.0,
    acceleration_rate=2.0,
    deceleration_rate=3.0,
    dwell_time=5.0,
    *,
    dt=1.0,
    seed=1,
    rounds=None
):
    """Uniform route. Solve threshold times exactly and sample every dt seconds."""
    if (
        n_stations < 2
        or min(station_spacing, cruise_speed, acceleration_rate, deceleration_rate, dt)
        <= 0
        or dwell_time < 0
    ):
        raise ValueError("Invalid route or kinematic parameters")
    a, b, d = acceleration_rate, deceleration_rate, station_spacing
    peak = min(cruise_speed, math.sqrt(2 * d / (1 / a + 1 / b)))
    coast = max(0.0, (d - peak**2 * (1 / a + 1 / b) / 2) / peak)
    t1 = peak / a
    t2 = t1 + coast
    travel = t2 + peak / b
    cycle = travel + dwell_time
    end = (n_stations - 1) * cycle - dwell_time
    t = current_value("round", 0) * dt
    leg = expr("floor", t / cycle)
    phase = t - leg * cycle
    done = t >= end
    position = choose(
        done,
        d * (n_stations - 1),
        leg * d
        + choose(
            phase < t1,
            phase * phase * (a / 2),
            choose(
                phase < t2,
                (phase - t1) * peak + peak**2 / (2 * a),
                choose(
                    phase < travel,
                    (phase - travel) * (phase - travel) * (-b / 2) + d,
                    d,
                ),
            ),
        ),
    )
    speed = choose(
        done,
        0.0,
        choose(
            phase < t1,
            phase * a,
            choose(
                phase < t2, peak, choose(phase < travel, (phase - travel) * (-b), 0.0)
            ),
        ),
    )
    acceleration = choose(
        done,
        0.0,
        choose(phase < t1, a, choose(phase < t2, 0.0, choose(phase < travel, -b, 0.0))),
    )
    sample = dict(
        time=t, position=position, speed=speed, acceleration=acceleration, complete=done
    )
    return world(
        "Tram",
        dict(time=0.0, position=0.0, speed=0.0, acceleration=0.0, complete=False),
        {"sample": Command({}, tuple(assign(k, v) for k, v in sample.items()))},
        {k: field(k) for k in sample},
        [Call("world", "sample")],
        math.ceil(end / dt) if rounds is None else rounds,
        seed,
        until="complete",
    )
