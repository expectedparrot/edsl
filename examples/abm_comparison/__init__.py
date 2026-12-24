"""EDSL plans for the three JuliaDynamics ABMFrameworksComparison declarations."""

from dataclasses import replace
from math import tau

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
    fold,
    let,
    local,
    put,
    splitmix_integer,
    splitmix_shuffle,
    when,
    within_radius,
)
from edsl.sharedstate import (
    StateType as T,
)
from examples.mesa_models.common import (
    bind,
    each,
    ids,
    neighbors,
    select,
    text,
    world,
)
from examples.mesa_models.continuous import wrap


class _Draws:
    """Choose a portable protocol when constructing the plan, before serialization."""

    def __init__(self, protocol):
        from edsl.sharedstate import seeded_integer, seeded_order

        if protocol not in ("sha256", "splitmix64"):
            raise ValueError("Unknown random protocol")
        self.integer, self.shuffle = (
            (splitmix_integer, splitmix_shuffle)
            if protocol == "splitmix64"
            else (seeded_integer, seeded_order)
        )
        self.key = current_value("key", "initial")
        self.seed = current_value("seed", "0")

    def draw(self, label, high=2**32):
        return self.integer(self.seed, 0, high, scope=label, key=self.key)

    def pick(self, values, label):
        options = local("options")
        return let("options", values, options.at(self.draw(label, options.length())))

    def chance(self, label, p):
        return self.draw(label) / 2**32 < p

    def shuffled(self, values, label):
        return self.shuffle(values, seed=self.seed, scope=label, key=self.key)


def _sweep(commands, view):
    return Sweep("world", commands, View("world", view))


def _adjacent(side, radius=1):
    # Sites with the same boundary conditions share a list of relative offsets.
    shapes, types, numbers = {}, {}, {}
    for i, cells in enumerate(neighbors(side, side, radius=radius)):
        offsets = tuple(j - i for j in cells)
        types[str(i)] = shapes.setdefault(offsets, str(len(shapes)))
        numbers[str(i)] = i
    return dict(
        offsets={key: list(seq) for seq, key in shapes.items()},
        types=types,
        numbers=numbers,
    )


def _offsets(site):
    return constant("offsets").indexed_get(constant("types").indexed_get(site))


def _number(site):
    return constant("numbers").indexed_get(site)


def schelling(large=False, *, settings=None, protocol="sha256"):
    """Residents evaluate the live grid. Each move swaps with one vacancy."""
    rng = _Draws(protocol)
    side, n, r, minimum = settings or ((100, 8000, 2, 8) if large else (40, 1000, 1, 3))
    empty = side**2 - n
    i = arg("id")
    inputs = {"id": T.text()}
    j = field("cursor")
    place = field("layout").at(j)
    group = choose(j < n // 2, 1, 2)
    me = field("residents").indexed_get(i)
    pos = me.get("site")
    neighbor = text(local("base") + local("delta"))
    matches = select(
        _offsets(pos),
        "delta",
        field("board").indexed_get(neighbor, 0) == me.get("group"),
    )
    happy = bind(matches.length() >= constant("threshold"), base=_number(pos))
    slot = text(rng.draw("vacancy", empty))
    dest = field("empty").indexed_get(slot)
    stay = field("happy")
    commands = {
        "shuffle": Command(
            {}, (assign("layout", rng.shuffled(constant("sites"), "placement")),)
        ),
        "place": Command(
            inputs,
            (
                put("residents", i, dict(id=i, site=place, group=group, happy=False)),
                put("board", place, group),
                assign("cursor", j + 1),
            ),
        ),
        "vacant": Command(inputs, (put("empty", i, place), assign("cursor", j + 1))),
        "decide": Command(inputs, (assign("happy", happy),)),
        "move": Command(
            inputs,
            (
                put(
                    "residents",
                    i,
                    dict(
                        id=i,
                        site=choose(stay, pos, dest),
                        group=me.get("group"),
                        happy=stay,
                    ),
                ),
                when(~stay, put("board", pos, 0)),
                when(~stay, put("board", dest, me.get("group"))),
                when(~stay, put("empty", slot, pos)),
            ),
        ),
    }
    plan = world(
        "Residents",
        dict(layout=[], cursor=0, residents={}, board={}, empty={}, happy=False),
        commands,
        dict(residents=field("residents"), vacancies=field("empty")),
        [_sweep(["decide", "move"], "order")],
        20,
        1,
        setup=[
            Call("world", "shuffle"),
            _sweep("place", "ids"),
            _sweep("vacant", "slots"),
        ],
        constants=dict(
            sites=ids(side**2),
            ids=ids(n),
            slots=ids(empty),
            threshold=minimum,
            **_adjacent(side, r)
        ),
        extra_views=dict(
            ids=constant("ids"),
            slots=constant("slots"),
            order=rng.shuffled(constant("ids"), "turn"),
        ),
    )
    return replace(plan, history=False)


def flocking(large=False, *, settings=None, protocol="sha256"):
    """Periodic displacements and Euclidean vision, with a fresh flock per seed."""
    rng = _Draws(protocol)
    size, n, vision = settings or ((150, 400, 15.0) if large else (100, 200, 5.0))
    birds = field("birds")
    key = arg("id")
    me = local("me")
    other = local("other")
    angle = rng.draw("angle", 2**53) * (tau / 2**53)
    initial = dict(
        id=field("next_id"),
        x=rng.draw("x", 2**53) * (size / 2**53),
        y=rng.draw("y", 2**53) * (size / 2**53),
        dx=expr("cos", angle),
        dy=expr("sin", angle),
        speed=1.0,
        vision=vision,
        separation=1.0,
        cohere=0.03,
        separate=0.015,
        match=0.05,
    )

    def heading(axis):
        delta = other.get(axis) - me.get(axis)
        return choose(
            delta > size / 2,
            delta - size,
            choose(delta < -size / 2, delta + size, delta),
        )

    # Use minimum-image headings for both steering and distance. Count only
    # visible birds and apply all three weights after summing the components.
    acc = local("acc")
    x, y = local("x"), local("y")
    d2 = x * x + y * y
    close = d2 < me.get("separation") * me.get("separation")
    visible = other.get("id") != me.get("id")
    contribution = bind(
        choose(
            visible,
            dict(
                n=acc.get("n") + 1,
                x=acc.get("x") + x,
                y=acc.get("y") + y,
                sx=acc.get("sx") - choose(close, x, 0.0),
                sy=acc.get("sy") - choose(close, y, 0.0),
                dx=acc.get("dx") + other.get("dx"),
                dy=acc.get("dy") + other.get("dy"),
            ),
            acc,
        ),
        x=heading("x"),
        y=heading("y"),
    )
    totals = fold(
        within_radius(
            birds,
            me.get("x"),
            me.get("y"),
            me.get("vision"),
            width=size,
            height=size,
            periodic=True,
        ),
        dict(n=0, x=0.0, y=0.0, sx=0.0, sy=0.0, dx=0.0, dy=0.0),
        item="other",
        accumulator="acc",
        body=contribution,
    )

    def steer(axis):
        sums = local("sums")
        force = (
            sums.get(axis) * me.get("cohere")
            + sums.get("s" + axis) * me.get("separate")
            + sums.get("d" + axis) * me.get("match")
        )
        return me.get("d" + axis) + force / choose(sums.get("n") > 0, sums.get("n"), 1)

    u, v, norm = local("u"), local("v"), local("norm")
    dx = choose(norm > 0.0, u / norm, me.get("dx"))
    dy = choose(norm > 0.0, v / norm, me.get("dy"))
    moved = {k: me.get(k) for k in initial}
    moved.update(
        x=wrap(me.get("x") + dx * me.get("speed"), size),
        y=wrap(me.get("y") + dy * me.get("speed"), size),
        dx=dx,
        dy=dy,
    )
    action = bind(
        moved,
        me=birds.indexed_get(key),
        sums=totals,
        u=steer("x"),
        v=steer("y"),
        norm=expr("sqrt", u * u + v * v),
    )
    commands = {
        "spawn": Command(
            {"id": T.text()},
            (put("birds", key, initial), assign("next_id", field("next_id") + 1)),
        ),
        "fly": Command({"id": T.text()}, (put("birds", key, action),)),
    }
    plan = world(
        "Flock",
        dict(birds={}, next_id=0),
        commands,
        dict(birds=birds),
        [_sweep("fly", "order")],
        100,
        1,
        setup=[_sweep("spawn", "ids")],
        constants=dict(ids=ids(n)),
        extra_views=dict(
            ids=constant("ids"), order=rng.shuffled(constant("ids"), "turn")
        ),
    )
    return replace(plan, history=False)


def wolf_sheep(large=False, *, settings=None, protocol="sha256"):
    """Separate species rosters. The phase order is sheep, wolves, then regrowth."""
    rng = _Draws(protocol)
    side, ns, nw, delay, ps, pw = settings or (
        (100, 1000, 500, 10, 0.4, 0.2) if large else (25, 60, 40, 20, 0.2, 0.1)
    )
    i = arg("id")
    tick = current_value("round", 0)
    inputs = {"id": T.text()}
    ready = field("ready")
    # The first grazing round is one after the countdown reaches zero.
    commands = {
        "grow": Command(
            inputs,
            (
                put(
                    "ready",
                    i,
                    choose(rng.chance("ripe", 0.5), 1, rng.draw("delay", delay) + 2),
                ),
            ),
        )
    }
    views = {"sites": constant("sites")}
    setup = [_sweep("grow", "sites")]
    schedule = []
    constants = dict(sites=ids(side**2), **_adjacent(side))
    state = dict(sheep={}, wolves={}, occupants={}, ready={}, action={}, next_id=0)
    occupants = field("occupants")
    counter = field("next_id")
    child = text(counter)
    for kind, count, p, gain in [("sheep", ns, ps, 5.0), ("wolves", nw, pw, 13.0)]:
        grazer = kind == "sheep"
        names = kind + "_ids"
        constants[names] = ids(count)
        views[names] = constant(names)
        group = field(kind)
        first = text(rng.draw("site", side**2))

        def animal(number, site, energy):
            x = expr("floor", _number(site) / side)
            return dict(
                id=number,
                site=site,
                x=x,
                y=_number(site) - x * side,
                energy=energy,
                prob=p,
                gain=gain,
            )

        def at(site):
            return occupants.indexed_get(site, [])

        spawn = [
            put(
                kind,
                child,
                animal(counter, first, rng.draw("energy", int(2 * gain)) + 1.0),
            ),
            assign("next_id", counter + 1),
        ]
        if grazer:
            spawn.append(put("occupants", first, at(first).appended(child)))
        commands["add_" + kind] = Command(inputs, tuple(spawn))
        setup.append(_sweep("add_" + kind, names))
        me = group.indexed_get(i)
        old = me.get("site")
        dest = local("site")
        if grazer:
            victim = ""
            fed = ready.indexed_get(dest) <= tick
        else:
            victim = choose(at(dest).length() > 0, rng.pick(at(dest), "prey"), "")
            fed = local("victim") != ""
        energy = local("energy")
        alive = energy >= (1.0 if grazer else 0.0)
        birth = alive & rng.chance("birth", me.get("prob"))
        decision = bind(
            dict(
                site=dest,
                alive=alive,
                birth=birth,
                fed=fed,
                victim=local("victim"),
                energy=choose(birth, energy / 2, energy),
            ),
            site=text(_number(old) + rng.pick(_offsets(old), "walk")),
            victim=victim,
            energy=me.get("energy") - 1.0 + choose(fed, me.get("gain"), 0.0),
        )
        commands["move_" + kind] = Command(inputs, (assign("action", decision),))
        a = field("action")
        site = a.get("site")
        alive = a.get("alive")
        born = a.get("birth")
        effects = [
            assign(kind, choose(alive, group, group.without_key(i))),
            when(alive, put(kind, i, animal(me.get("id"), site, a.get("energy")))),
            when(born, put(kind, child, animal(counter, site, a.get("energy")))),
            when(born, assign("next_id", counter + 1)),
        ]
        if grazer:
            arriving = at(site).appended(i)
            effects.extend(
                [
                    put("occupants", old, at(old).removed(i)),
                    when(
                        alive,
                        put(
                            "occupants",
                            site,
                            choose(born, arriving.appended(child), arriving),
                        ),
                    ),
                    when(a.get("fed"), put("ready", site, tick + delay)),
                ]
            )
        else:
            prey = a.get("victim")
            sheep = field("sheep")
            effects.extend(
                [
                    assign(
                        "sheep", choose(a.get("fed"), sheep.without_key(prey), sheep)
                    ),
                    when(a.get("fed"), put("occupants", site, at(site).removed(prey))),
                ]
            )
        commands["settle_" + kind] = Command(inputs, tuple(effects))
        views[kind + "_order"] = rng.shuffled(
            each(group.values(), "a", text(local("a").get("id"))), kind
        )
        schedule.append(_sweep(["move_" + kind, "settle_" + kind], kind + "_order"))
    plan = world(
        "Ecosystem",
        state,
        commands,
        dict(
            sheep=field("sheep"),
            wolves=field("wolves"),
            grass=select(ready.values(), "due", local("due") <= tick + 1).length(),
        ),
        schedule,
        100,
        1,
        constants=constants,
        setup=setup,
        extra_views=views,
    )
    return replace(plan, history=False)


MODELS = {"Schelling": schelling, "Flocking": flocking, "WolfSheep": wolf_sheep}
