"""Replace the two search decisions in job_search with an empirical policy."""

from dataclasses import replace
from edsl.examples.shared_state.job_search import job_search
from edsl.sharedstate import (
    Command,
    Each,
    Param,
    StateType as T,
    Views,
    View,
    arg,
    assign,
    choose,
    constant,
    current_value,
    expr,
    field,
    filter_items,
    let,
    local,
    map_sequence,
    reduce,
    splitmix_shuffle,
    take,
)

BINS = 10
POINTS = 81
STEP = 0.0625
DRAWS = 24


def halton(index, base):
    value, scale = 0.0, 1.0
    while index:
        index, digit = divmod(index, base)
        scale /= base
        value += digit * scale
    return value


def cap(x, lo, hi):
    return choose(x < lo, lo, choose(x > hi, hi, x))


def integrals(cdf):
    """Integral of each piecewise linear CDF at its knots."""
    values = []
    for i, p in enumerate(cdf):
        values.append(
            0.0 if i % POINTS == 0 else values[-1] + STEP * (cdf[i - 1] + p) / 2
        )
    return values


def decision(tasks, *, realized):
    y = local("y")
    available = y - field("reserve")
    dot = field("skills").at(0) * tasks.at(0)
    for k in range(1, 5):
        dot = dot + field("skills").at(k) * tasks.at(k)
    quality = expr("floor", (reduce("sum", tasks) * 0.5 - 0.625) * 8.0)
    # Type v = productivity - reservation wage. For a symmetric monotone
    # first-price rule the optimal employer margin is v - integral(G)/G(v),
    # where G is the CDF of the greatest competing type (including no bid).
    v = available
    if realized:
        v = v * (
            choose(current_value("index") == arg("probe"), arg("shift"), 0.0) + 1.0
        )
    x, ix, cdf = local("x"), local("ix"), arg("cdf")
    start = local("bin") * POINTS + ix
    p, m = local("p"), local("margin")
    prob = cdf.at(start) + (x - ix) * (cdf.at(start + 1) - cdf.at(start))
    area = arg("areas").at(start) + (x - ix) * STEP * (cdf.at(start) + p) * 0.5
    offer = x * STEP - area / p
    out = dict(chance=p, gain=p * (available - m) - field("fee"))
    if realized:
        out.update(
            worker=current_value("index"),
            job=local("j"),
            output=y,
            wage=y - m,
            margin=m,
        )
    quote = let(
        "x",
        cap(v / STEP, 0.0, float(POINTS - 1)),
        let(
            "ix",
            expr("minimum", expr("floor", x), POINTS - 2),
            let("p", prob, let("margin", offer, out)),
        ),
    )
    return let("y", dot, let("bin", cap(quality, 0, BINS - 1), quote))


def search_count():
    # Ex ante, price a random listing with independent integration points,
    # never the worker's actual sample. Approximate value by the first win.
    quotes = map_sequence(
        constant("prior"), item="t", value_expr=decision(local("t"), realized=False)
    )
    active = filter_items(quotes, item="q", predicate=local("q").get("gain") > 0.0)

    def avg(key):
        return reduce(
            "sum",
            map_sequence(local("active"), item="row", value_expr=local("row").get(key)),
        ) / float(DRAWS)

    costs = field("fee") * local("active").length() / float(DRAWS)
    miss = local("prob") * -1.0 + 1.0
    marginal = expr("power", miss, local("j")) * (local("gain") + costs) - costs
    count = filter_items(
        constant("jobs"), item="j", predicate=marginal > arg("price")
    ).length()
    return let(
        "active", active, let("prob", avg("chance"), let("gain", avg("gain"), count))
    )


def plan(batch=128):
    base = job_search()
    workers = base.machines["workers"]
    worker = base.machine("workers")
    prior = [[halton(i, b) for b in (2, 3, 5, 7, 11)] for i in range(101, 101 + DRAWS)]
    # Antithetic integration points keep each coordinate's mean exactly 1/2.
    for i in range(DRAWS // 2):
        prior[i + DRAWS // 2] = [1.0 - x for x in prior[i]]
    cdf = [max(1e-6, min(1.0, j * STEP / 2.1) ** 2) for j in range(POINTS)] * BINS
    shuffled = splitmix_shuffle(
        constant("jobs"),
        seed=current_value("seed"),
        scope="listings",
        key=current_value("key"),
    )
    change = choose(current_value("index") == arg("probe"), arg("extra"), 0)
    count = let("count", search_count() + change, cap(local("count"), 0, 20))
    quotes = map_sequence(
        field("sample"),
        item="j",
        value_expr=let(
            "tasks",
            arg("tasks").at(local("j")),
            decision(local("tasks"), realized=True),
        ),
    )
    vector = T.sequence(T.number())
    common = dict(cdf=vector, areas=vector, probe=T.integer())
    worker = replace(
        worker,
        constants={**worker.constants, "prior": prior},
        commands={
            **worker.commands,
            "buy": Command(
                {**common, "price": T.number(minimum=0.0), "extra": T.integer()},
                (assign("sample", take(shuffled, count)),),
            ),
            "consider": Command(
                {**common, "tasks": T.sequence(vector), "shift": T.number()},
                (assign("quotes", quotes),),
            ),
        },
        view={
            **worker.view,
            "n": field("sample").length(),
            "reserve": field("reserve"),
            "fee": field("fee"),
        },
    )
    setup = list(base.setup)
    common_args = dict(cdf=Param("cdf"), areas=Param("areas"), probe=Param("probe"))
    setup[2] = Each(
        "workers",
        "buy",
        {**common_args, "price": Param("price"), "extra": Param("extra")},
    )
    setup[3] = Each(
        "workers",
        "consider",
        {**common_args, "tasks": Views("jobs", "tasks"), "shift": Param("shift")},
    )
    return replace(
        base,
        machines={**base.machines, "workers": replace(workers, machine=worker)},
        setup=setup,
        repetitions=batch,
        parameters=dict(
            price=base.parameters["price"],
            probe=-1,
            extra=0,
            shift=0.0,
            cdf=cdf,
            areas=integrals(cdf),
        ),
        record=dict(
            tasks=Views("jobs", "tasks"),
            hires=Views("jobs", "hire"),
            bids=View("board", "bids"),
            sizes=Views("workers", "n"),
            reserves=Views("workers", "reserve"),
            fees=Views("workers", "fee"),
            declines=Views("jobs", "cursor"),
        ),
    )
