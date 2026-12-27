"""Epstein's toroidal civil violence model."""

from random import Random

from edsl.sharedstate import (
    Command,
    Sweep,
    View,
    arg,
    assign,
    choose,
    constant,
    exp,
    field,
    local,
    put,
    round_ratio,
    when,
)
from edsl.sharedstate import (
    StateType as T,
)

from .common import bind, draw, each, offsets, pick, select, shuffled, text, world


def epstein_civil_violence(
    width=40,
    height=40,
    citizen_density=0.7,
    cop_density=0.04,
    citizen_vision=7,
    cop_vision=7,
    legitimacy=0.82,
    max_jail_term=30,
    active_threshold=0.1,
    arrest_prob_constant=2.3,
    movement=True,
    max_iters=1000,
    activation_order="Random",
    grid_type="Von Neumann",
    *,
    seed=1,
    rounds=10,
    layout_seed=None,
):
    if min(citizen_density, cop_density) < 0 or citizen_density + cop_density > 1:
        raise ValueError("Invalid densities")
    if activation_order not in ("Random", "Sequential") or grid_type not in (
        "Von Neumann",
        "Moore",
    ):
        raise ValueError("Invalid activation order or grid type")
    rng = Random(seed if layout_seed is None else layout_seed)
    sites, traits, positions, states, sentences = {}, {}, {}, {}, {}
    for x in range(width):
        for y in range(height):
            draw_type = rng.random()
            if draw_type >= citizen_density + cop_density:
                continue
            key = str(len(states))
            site = f"{x}:{y}"
            sites[site] = key
            positions[key] = site
            if draw_type < citizen_density:
                states[key] = "quiet"
                traits[key] = dict(hardship=rng.random(), risk=rng.random())
                sentences[key] = 0
            else:
                states[key] = "cop"
    coordinates = {
        f"{x}:{y}": dict(x=x, y=y) for x in range(width) for y in range(height)
    }
    i = arg("id")
    status = field("status")
    position = field("position")
    jail = field("jail")
    occupancy = field("occupancy")
    cop = status.indexed_get(i) == "cop"
    serving = jail.indexed_get(i, 0) > 0
    offset = local("offset")

    def axis(k, size):
        delta = local("start").get(k) + offset.get(k)
        return choose(delta >= size, delta - size, delta)

    near = each(
        choose(cop, constant("police"), constant("citizen")),
        "offset",
        text(axis("x", width), ":", axis("y", height)),
    )
    occupant = occupancy.indexed_get(local("site"), "")
    officers = select(local("neighbors"), "j", status.indexed_get(local("j")) == "cop")
    active = select(local("neighbors"), "j", status.indexed_get(local("j")) == "active")
    rate = round_ratio(
        officers.length(), local("active").length() + 1, rounding="half_even"
    )
    risk = exp(rate * (-arrest_prob_constant)) * (-1) + 1
    traits_i = constant("traits").indexed_get(i)
    motive = traits_i.get("hardship") * (1 - legitimacy) - traits_i.get("risk") * local(
        "prob"
    )
    action = bind(
        dict(
            move=choose(
                (local("open").length() > 0) & movement,
                pick(local("open"), "empty"),
                position.indexed_get(i),
            ),
            arrest=choose(
                cop & (local("active").length() > 0),
                pick(local("active"), "arrest"),
                "",
            ),
            state=choose(
                cop, "cop", choose(motive > active_threshold, "active", "quiet")
            ),
            prob=local("prob"),
        ),
        start=constant("coords").indexed_get(position.indexed_get(i)),
        near=near,
        open=select(local("near"), "site", occupant == ""),
        neighbors=each(local("near"), "site", occupant),
        active=active,
        prob=risk,
    )
    plan = field("plan")
    victim = plan.get("arrest")
    arrest = ~serving & (victim != "")
    inputs = {"id": T.text()}
    commands = dict(
        assess=Command(inputs, (when(~serving, assign("plan", action)),)),
        act=Command(
            inputs,
            (
                when(serving, put("jail", i, jail.indexed_get(i) - 1)),
                when(~serving, put("status", i, plan.get("state"))),
                when(~serving & ~cop, put("probability", i, plan.get("prob"))),
                when(arrest, put("status", victim, "arrested")),
                when(arrest, put("jail", victim, draw("sentence", max_jail_term + 1))),
                when(~serving, put("occupancy", position.indexed_get(i), "")),
                when(~serving, put("occupancy", plan.get("move"), i)),
                when(~serving, put("position", i, plan.get("move"))),
            ),
        ),
    )
    order = constant("ids")
    if activation_order == "Random":
        order = shuffled(order, "activation")

    def vision(r):
        return offsets(r, grid_type == "Moore", (width, height))

    return world(
        "District",
        dict(
            status=states,
            jail=sentences,
            occupancy=sites,
            position=positions,
            probability={},
            plan={},
        ),
        commands,
        dict(
            status=status,
            position=position,
            jail=jail,
            arrest_probability=field("probability"),
            **{
                k: select(status.values(), "value", local("value") == k).length()
                for k in ("active", "quiet", "arrested")
            },
        ),
        [Sweep("world", ["assess", "act"], View("world", "order"))],
        min(rounds, max_iters),
        seed,
        constants=dict(
            ids=list(states),
            coords=coordinates,
            traits=traits,
            police=vision(cop_vision),
            citizen=vision(citizen_vision),
        ),
        extra_views=dict(order=order),
    )
