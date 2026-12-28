"""Wolf–sheep predation with continuous headings and discrete grass patches."""

import math
from random import Random

from edsl.sharedstate import (
    Command,
    Sweep,
    View,
    append,
    arg,
    assign,
    choose,
    current_value,
    expr,
    field,
    local,
    put,
    when,
)
from edsl.sharedstate import (
    StateType as T,
)

from .common import bind, chance, draw, pick, select, shuffled, text, world
from .continuous import wrap


def wolf_sheep(
    width=20,
    height=20,
    initial_sheep=100,
    initial_wolves=50,
    sheep_reproduce=0.04,
    wolf_reproduce=0.05,
    wolf_gain_from_food=20.0,
    grass=True,
    grass_regrowth_time=30,
    sheep_gain_from_food=4.0,
    *,
    rounds=10,
    seed=1,
):
    if (
        min(width, height, grass_regrowth_time) <= 0
        or min(initial_sheep, initial_wolves) < 0
    ):
        raise ValueError("Invalid world dimensions, counts or regrowth time")
    rng = Random(seed)
    animals = {}
    groups = {"sheep": [], "wolves": []}
    for kind, n, gain in [
        ("sheep", initial_sheep, sheep_gain_from_food),
        ("wolves", initial_wolves, wolf_gain_from_food),
    ]:
        for _ in range(n):
            key = str(len(animals))
            animals[key] = dict(
                x=rng.random() * width,
                y=rng.random() * height,
                energy=rng.random() * 2 * gain,
                heading=rng.random() * math.tau,
            )
            groups[kind].append(key)
    patches = (
        {
            f"{x}:{y}": (
                0 if rng.choice([True, False]) else rng.randrange(grass_regrowth_time)
            )
            for x in range(width)
            for y in range(height)
        }
        if grass
        else {}
    )
    tick = current_value("round", 0)
    i = arg("id")
    now = field("animals")
    me = now.indexed_get(i)
    heading = me.get("heading") + (draw("left", 50) - draw("right", 50)) * (
        math.pi / 180
    )
    x = wrap(me.get("x") + expr("cos", heading), width)
    y = wrap(me.get("y") + expr("sin", heading), height)

    def cell(x, y):
        return text(expr("floor", x), ":", expr("floor", y))

    patch = cell(x, y)
    other = now.indexed_get(local("j"))
    food = select(
        field("sheep"), "j", cell(other.get("x"), other.get("y")) == local("patch")
    )
    schedule = []
    commands = {}
    order = {}
    inputs = {"id": T.text()}
    ready = field("ready")
    action = field("action")
    for kind, p, gain in (
        ("sheep", sheep_reproduce, sheep_gain_from_food),
        ("wolves", wolf_reproduce, wolf_gain_from_food),
    ):
        sheep = kind == "sheep"
        grazing = sheep and grass
        if sheep:
            victim = ""
            # Mesa processes the scheduled move before same-time regrowth.
            ate = ready.indexed_get(local("patch")) < tick if grass else False
        else:
            victim = bind(
                choose(local("food").length() > 0, pick(local("food"), "prey"), ""),
                food=food,
            )
            ate = local("victim") != ""
        energy = me.get("energy")
        if not sheep or grass:
            energy = energy - 1 + choose(ate, gain, 0.0)
        reproduction = (local("energy") >= 0) & chance("birth", p)
        changed = bind(
            dict(
                x=x,
                y=y,
                heading=heading,
                energy=choose(reproduction, local("energy") / 2, local("energy")),
                reproduce=reproduction,
                patch=local("patch"),
                ate=ate,
                victim=local("victim"),
            ),
            patch=patch,
            victim=victim,
            energy=energy,
        )
        move = "move_" + kind
        settle = "settle_" + kind
        commands[move] = Command(inputs, (assign("action", changed),))
        alive = action.get("energy") >= 0
        child = text(field("next_id"))

        def animal(angle):
            return dict(
                x=action.get("x"),
                y=action.get("y"),
                energy=action.get("energy"),
                heading=angle,
            )

        # All effects read one snapshot. Remove a victim before writing either survivor.
        updated = choose(alive, now, now.without_key(i))
        effects = []
        if not sheep:
            updated = choose(
                action.get("ate"), updated.without_key(action.get("victim")), updated
            )
            effects.append(
                when(
                    action.get("ate"),
                    assign("sheep", field("sheep").removed(action.get("victim"))),
                )
            )
        if grazing:
            effects.append(
                when(
                    action.get("ate"),
                    put("ready", action.get("patch"), tick + grass_regrowth_time),
                )
            )
        effects.extend(
            [
                assign("animals", updated),
                when(alive, put("animals", i, animal(action.get("heading")))),
                when(~alive, assign(kind, field(kind).removed(i))),
                when(
                    action.get("reproduce"),
                    put("animals", child, animal(draw("angle") * (math.tau / 2**32))),
                ),
                when(action.get("reproduce"), append(kind, child)),
                when(action.get("reproduce"), assign("next_id", field("next_id") + 1)),
            ]
        )
        commands[settle] = Command(inputs, tuple(effects))
        order[kind + "_order"] = shuffled(field(kind), kind)
        schedule.append(Sweep("world", [move, settle], View("world", kind + "_order")))
    return world(
        "Meadow",
        dict(**groups, animals=animals, action={}, next_id=len(animals), ready=patches),
        commands,
        dict(
            sheep=field("sheep"),
            wolves=field("wolves"),
            animals=now,
            grass=select(ready.values(), "due", local("due") <= tick).length(),
            ready=ready,
        ),
        schedule,
        rounds,
        seed,
        extra_views=order,
    )
