"""Construction helpers. All dynamics reside in serializable EDSL expressions."""

from itertools import product

from edsl.sharedstate import (
    Machine,
    Simulation,
    View,
    choose,
    constant,
    current_value,
    expr,
    filter_items,
    fold,
    let,
    local,
    map_sequence,
    reduce,
    seeded_integer,
    seeded_order,
    state_field,
)
from edsl.sharedstate import (
    StateType as T,
)


def neighbors(width, height, *, torus=False, radius=1, moore=True):
    """Column-major indices, in Mesa offset order. Deduplicate wrapped cells."""
    if min(width, height, radius) < 1:
        raise ValueError("Positive dimensions and radius required")
    offsets = [
        (dx, dy)
        for dx, dy in product(range(-radius, radius + 1), repeat=2)
        if (dx or dy) and (moore or abs(dx) + abs(dy) <= radius)
    ]
    for x, y in product(range(width), range(height)):
        cells = {}
        for dx, dy in offsets:
            a, b = x + dx, y + dy
            if torus:
                a, b = a % width, b % height
            if 0 <= a < width and 0 <= b < height and (a, b) != (x, y):
                cells[a * height + b] = None
        yield list(cells)


def ids(n):
    return [str(i) for i in range(n)]


def text(*parts):
    return expr("concat", *parts)


def draw(label, high=2**32):
    return seeded_integer(
        current_value("seed", "0"),
        0,
        high,
        scope=label,
        key=current_value("key", "initial"),
    )


def chance(label, p):
    return draw(label) / 2**32 < p


def pick(values, label):
    return let(
        "options", values, local("options").at(draw(label, local("options").length()))
    )


def shuffled(values, label):
    return seeded_order(
        values,
        seed=current_value("seed", "0"),
        scope=label,
        key=current_value("key", "initial"),
    )


def bind(body, **bindings):
    for name, value in reversed(bindings.items()):
        body = let(name, value, body)
    return body


def each(values, name, value):
    return map_sequence(values, item=name, value_expr=value)


def select(values, name, test):
    return filter_items(values, item=name, predicate=test)


def total(values):
    return reduce("sum", values)


def best(values, name, score):
    """First maximum, including ties. Requires a nonempty input."""
    item = local(name)
    prev = local("winner")
    return fold(
        values,
        None,
        item=name,
        accumulator="winner",
        body=let(
            "merit",
            score,
            choose(
                (prev == None) | (local("merit") > prev.get("score")),  # noqa: E711
                {"score": local("merit"), "value": item},
                prev,
            ),
        ),
    ).get("value")


def world(
    name,
    initial,
    commands,
    views,
    schedule,
    rounds,
    seed,
    *,
    constants=None,
    setup=None,
    parameters=None,
    until=None,
    extra_views=None
):
    """A machine owns a mutable roster. Store initial tables as data constants."""
    types = {
        list: T.sequence,
        dict: T.map,
        str: T.text,
        int: T.integer,
        float: T.number,
        bool: T.boolean,
    }
    model = Machine(
        name=name,
        constants={**(constants or {}), "initial": initial},
        fields={
            k: state_field(types[type(v)](), constant("initial." + k))
            for k, v in initial.items()
        },
        commands=commands,
        view={**views, **(extra_views or {})},
    )
    return Simulation(
        machines={"world": model},
        schedule=schedule,
        setup=setup or [],
        parameters=parameters or {},
        record={k: View("world", k) for k in views},
        max_rounds=rounds,
        seed=seed,
        until=View("world", until) if until else None,
    )


def offsets(radius, moore=False, torus=None):
    """Unique offsets in breadth-first order. Wrap once at construction if requested."""
    if radius < 1:
        raise ValueError("Vision must be positive")
    steps = [
        (dx, dy)
        for dx, dy in product((-1, 0, 1), repeat=2)
        if (dx or dy) and (moore or not dx * dy)
    ]
    seen = {(0, 0)}
    layer = [(0, 0)]
    result = []
    for r in range(1, radius + 1):
        next_layer = []
        for x, y in layer:
            for dx, dy in steps:
                a, b = x + dx, y + dy
                if torus:
                    a, b = a % torus[0], b % torus[1]
                if (a, b) not in seen:
                    seen.add((a, b))
                    next_layer.append((a, b))
                    result.append(dict(x=a, y=b, r=r))
        layer = next_layer
    return result
