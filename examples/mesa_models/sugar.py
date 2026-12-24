"""Sugarscape G1mt. Both commodities regrow by one unit per tick up to capacity."""

from pathlib import Path
from random import Random

from edsl.sharedstate import (
    Call,
    Command,
    Param,
    Sweep,
    View,
    arg,
    assign,
    choose,
    constant,
    current_value,
    exp,
    expr,
    field,
    iterate,
    local,
    put,
    reduce,
    when,
)
from edsl.sharedstate import (
    StateType as T,
)

from .common import bind, each, offsets, pick, select, shuffled, text, total, world


def _welfare(person, sugar, spice):
    ms, mp = person.get("ms"), person.get("mp")
    return expr("power", sugar, ms / (ms + mp)) * expr("power", spice, mp / (ms + mp))


def _mrs(person, sugar, spice):
    return (spice / person.get("mp")) / (sugar / person.get("ms"))


def _site(x, y):
    return text(x, ":", y)


def _neighbors(me, width, height):
    d = local("d")
    x, y = me.get("x") + d.get("x"), me.get("y") + d.get("y")
    valid = (
        (d.get("r") <= me.get("vision"))
        & (x >= 0)
        & (x < width)
        & (y >= 0)
        & (y < height)
    )
    return each(
        select(constant("offsets"), "d", valid),
        "d",
        dict(
            x=x,
            y=y,
            key=_site(x, y),
            dist=expr("sqrt", d.get("x") * d.get("x") + d.get("y") * d.get("y")),
        ),
    )


def _harvest(width, height, max_capacity):
    me = local("me")
    site = local("site")
    key = site.get("key")
    open_sites = select(
        _neighbors(me, width, height),
        "site",
        field("occupant").indexed_get(key, "") == "",
    )
    here = dict(
        x=me.get("x"), y=me.get("y"), key=_site(me.get("x"), me.get("y")), dist=0.0
    )
    # Both stocks are harvested together. The last harvest date is sufficient
    # to reconstruct the exact regrown quantities without a daily raster pass.
    elapsed = current_value("round", 0) - field("harvested").indexed_get(
        key, -max_capacity
    )

    def stock(k):
        return expr(
            "minimum", elapsed, constant("capacity").indexed_get(key).get(k)
        ) + me.get(k)

    choice = bind(
        dict(
            site=site,
            sugar=local("sugar"),
            spice=local("spice"),
            welfare=_welfare(me, local("sugar"), local("spice")),
        ),
        sugar=stock("sugar"),
        spice=stock("spice"),
    )
    x = local("x")
    high = local("high")
    dist = x.get("site").get("dist")
    close = local("nearest")
    winner = local("winner")
    cell = winner.get("site")
    return bind(
        me.with_item("x", cell.get("x"))
        .with_item("y", cell.get("y"))
        .with_item("sugar", winner.get("sugar") - me.get("ms"))
        .with_item("spice", winner.get("spice") - me.get("mp")),
        me=field("people").indexed_get(arg("id")),
        candidates=each(open_sites.appended(here), "site", choice),
        high=reduce_max(each(local("candidates"), "x", x.get("welfare"))),
        top=select(local("candidates"), "x", high - x.get("welfare") <= high * 1e-9),
        nearest=reduce_max(each(local("top"), "x", dist * (-1))) * (-1),
        winner=pick(select(local("top"), "x", dist - close <= dist * 0.01), "tie"),
    )


def reduce_max(values):
    return reduce("max", values)


def _trade():
    """Repeat a bilateral exchange until a further sale would violate a constraint."""
    pair = arg("pair")
    state = local("deal")
    a, b = local("a"), local("b")

    def amounts(person):
        return person.get("sugar"), person.get("spice")

    def better(old, new):
        return _welfare(old, *amounts(new)) > _welfare(old, *amounts(old))

    def ratio(person):
        return _mrs(person, *amounts(person))

    ra, rb = local("ra"), local("rb")
    price = local("price")
    direction = choose(ra > rb, 1, -1)
    ds = choose(price >= 1, 1, expr("floor", expr("power", price, -1))) * direction
    dp = choose(price >= 1, expr("floor", price), 1) * direction

    def proposal(person, sign):
        return person.with_item("sugar", person.get("sugar") + ds * sign).with_item(
            "spice", person.get("spice") - dp * sign
        )

    def positive(person):
        return (person.get("sugar") > 0) & (person.get("spice") > 0)

    na, nb = local("na"), local("nb")
    different = expr("absolute", ra - rb) > choose(ra > rb, ra, rb) * 1e-9
    no_crossing = choose(ra > rb, ratio(na) >= ratio(nb), ratio(nb) >= ratio(na))
    feasible = (
        different
        & positive(na)
        & positive(nb)
        & better(a, na)
        & better(b, nb)
        & no_crossing
    )
    step = bind(
        choose(
            feasible,
            dict(
                a=na,
                b=nb,
                done=False,
                trades=state.get("trades").appended(
                    dict(a=pair.get("a"), b=pair.get("b"), price=price)
                ),
            ),
            state.with_item("done", True),
        ),
        a=state.get("a"),
        b=state.get("b"),
        ra=ratio(a),
        rb=ratio(b),
        price=expr("sqrt", ra * rb),
        na=proposal(a, 1),
        nb=proposal(b, -1),
    )
    people = field("people")
    return iterate(
        dict(
            a=people.indexed_get(pair.get("a")),
            b=people.indexed_get(pair.get("b")),
            trades=[],
            done=False,
        ),
        state="deal",
        until=state.get("done"),
        step=step,
        max_steps=10000,
    )


def sugarscape_g1mt(
    initial_population=200,
    endowment_min=25,
    endowment_max=50,
    metabolism_min=1,
    metabolism_max=5,
    vision_min=1,
    vision_max=5,
    enable_trade=True,
    *,
    seed=1,
    rounds=10,
    initial=None,
    landscape=None,
):
    if landscape is None:
        landscape = [
            list(map(int, line.split()))
            for line in Path(__file__)
            .with_name("sugar-map.txt")
            .read_text()
            .splitlines()
        ]
    width, height = len(landscape), len(landscape[0])
    if not all(len(row) == height and all(v >= 0 for v in row) for row in landscape):
        raise ValueError(
            "Expected rectangular resource map with nonnegative capacities"
        )
    coords = [(x, y) for x in range(width) for y in range(height)]
    capacity = {
        f"{x}:{y}": dict(sugar=landscape[x][y], spice=landscape[x][-1 - y])
        for x, y in coords
    }
    rng = Random(seed)
    if initial is None:
        initial = [
            dict(
                x=x,
                y=y,
                sugar=rng.randint(endowment_min, endowment_max),
                spice=rng.randint(endowment_min, endowment_max),
                ms=rng.randint(metabolism_min, metabolism_max),
                mp=rng.randint(metabolism_min, metabolism_max),
                vision=rng.randint(vision_min, vision_max),
            )
            for x, y in rng.sample(coords, initial_population)
        ]
    traders = {str(i): row for i, row in enumerate(initial, 1)}
    occupants = {f"{v['x']}:{v['y']}": k for k, v in traders.items()}
    if len(occupants) != len(traders) or not occupants.keys() <= capacity.keys():
        raise ValueError("Expected distinct in-bounds traders")
    if any(
        min(v[k] for k in ("sugar", "spice", "ms", "mp", "vision")) <= 0
        for v in initial
    ):
        raise ValueError("Trader stocks, metabolism and vision must be positive")
    i = arg("id")
    inputs = {"id": T.text()}
    people = field("people")
    roster = field("roster")
    before = people.indexed_get(i)
    after = field("after")
    alive = (after.get("sugar") > 0) & (after.get("spice") > 0)
    old = _site(before.get("x"), before.get("y"))
    dest = _site(after.get("x"), after.get("y"))
    neighbor = field("occupant").indexed_get(local("site").get("key"), "")
    partners = bind(
        each(
            select(_neighbors(local("me"), width, height), "site", neighbor != ""),
            "site",
            dict(a=i, b=neighbor),
        ),
        me=before,
    )
    pair = arg("pair")
    result = field("result")
    trades = field("trades")
    volume = trades.length()
    price = choose(
        volume > 0,
        exp(total(each(trades, "t", expr("log", local("t").get("price")))) / volume),
        -1.0,
    )
    commands = {
        "start": Command(
            {"trade": T.boolean()},
            (assign("trade", arg("trade")), assign("trades", []), assign("pairs", [])),
        ),
        "harvest": Command(
            inputs,
            (assign("after", _harvest(width, height, max(map(max, landscape)))),),
        ),
        "settle": Command(
            inputs,
            (
                put("occupant", old, ""),
                when(alive, put("occupant", dest, i)),
                put("harvested", dest, current_value("round", 0)),
                when(alive, put("people", i, after)),
                when(~alive, assign("people", people.without_key(i))),
                when(~alive, assign("roster", roster.removed(i))),
            ),
        ),
        "visit": Command(inputs, (assign("pairs", field("pairs") + partners),)),
        "trade": Command({"pair": T.map()}, (assign("result", _trade()),)),
        "book": Command(
            {"pair": T.map()},
            (
                put("people", pair.get("a"), result.get("a")),
                put("people", pair.get("b"), result.get("b")),
                assign("trades", trades + result.get("trades")),
            ),
        ),
    }
    return world(
        "Sugarscape",
        dict(
            people=traders,
            roster=list(traders),
            occupant=occupants,
            harvested={},
            trades=[],
            pairs=[],
            trade=False,
            after={},
            result={},
        ),
        commands,
        dict(
            traders=people,
            count=roster.length(),
            volume=volume,
            price=price,
            trades=trades,
            harvested=field("harvested"),
        ),
        [
            Call("world", "start", {"trade": Param("enable_trade")}),
            Sweep("world", ["harvest", "settle"], View("world", "movers")),
            Sweep("world", "visit", View("world", "sellers")),
            Sweep("world", ["trade", "book"], View("world", "pairs"), item="pair"),
        ],
        rounds,
        seed,
        constants=dict(
            capacity=capacity,
            offsets=offsets(max((v["vision"] for v in initial), default=1)),
        ),
        parameters=dict(enable_trade=enable_trade),
        extra_views=dict(
            movers=shuffled(roster, "move"),
            sellers=choose(field("trade"), shuffled(roster, "trade"), []),
            pairs=field("pairs"),
        ),
    )
