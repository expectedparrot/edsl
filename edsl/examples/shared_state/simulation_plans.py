"""Runnable examples of composition. No models, callbacks or remote services."""

from edsl.sharedstate import (
    Call,
    Command,
    Complete,
    Each,
    Machine,
    Member,
    Param,
    Population,
    Schedule,
    Simulation,
    StateType as T,
    View,
    Views,
    arg,
    assign,
    choose,
    current_value,
    expr,
    field,
    fold,
    local,
    map_sequence,
    reduce,
    seeded_integer,
    state_field,
)


def _mean(values):
    # Give both runtimes the same floating-point addition order. Python sum()
    # may compensate for rounding while Rust's general sum is left-to-right.
    total = fold(
        values,
        0.0,
        item="value",
        accumulator="total",
        body=local("total") + local("value"),
        accumulator_type=T.number(),
    )
    return total / values.length()


def opinions(mode="simultaneous"):
    """Average toward peers. The mean is invariant only with simultaneous reads."""
    opinion = field("opinion")
    opinions = arg("opinions")
    mean = _mean(opinions)
    person = Machine(
        name="Person",
        constants={},
        fields={"opinion": state_field(T.number(), 0.0)},
        commands={
            "start": Command(
                {"initial": T.number()}, (assign("opinion", arg("initial")),)
            ),
            "listen": Command(
                {
                    "opinions": T.sequence(T.number()),
                    "weight": T.number(minimum=0, maximum=1),
                },
                (assign("opinion", opinion + arg("weight") * (mean - opinion)),),
            ),
        },
        view={"opinion": opinion},
    )
    # A separate observer decides when the group has reached consensus.
    values = arg("values")
    spread = reduce("max", values) + reduce(
        "max", map_sequence(values, item="x", value_expr=local("x") * -1)
    )
    monitor = Machine(
        name="Monitor",
        constants={},
        fields={
            "spread": state_field(T.number(), 0.0),
            "mean": state_field(T.number(), 0.0),
        },
        commands={
            "measure": Command(
                {"values": T.sequence(T.number())},
                (
                    assign("spread", spread),
                    assign("mean", _mean(values)),
                ),
            )
        },
        view={"spread": field("spread"), "mean": field("mean")},
        complete_when=field("spread") < 0.001,
    )
    group = Views("people", "opinion")
    measure = Call("observer", "measure", {"values": group})
    return Simulation(
        machines={
            "people": Population(
                person, members=[{"initial": v} for v in (0.0, 0.25, 0.75, 1.0)]
            ),
            "observer": monitor,
        },
        setup=[Each("people", "start", {"initial": Member("initial")}), measure],
        schedule=Schedule(
            [
                Each(
                    "people",
                    "listen",
                    {"opinions": group, "weight": Param("weight")},
                    mode=mode,
                ),
                measure,
            ]
        ),
        parameters={"weight": 0.5},
        until=Complete("observer"),
        max_rounds=40,
        record={
            "mean": View("observer", "mean"),
            "spread": View("observer", "spread"),
            "opinions": group,
        },
    )


def epidemic():
    """Toy epidemic on a twelve-node ring. One tick of activity, then immunity.

    This discrete illustration uses invented probabilities and no biological data.
    """
    state = field("status")
    statuses = arg("statuses")
    adjacent = (statuses.at(arg("left")) == "active") | (
        statuses.at(arg("right")) == "active"
    )
    draw = seeded_integer(
        current_value("seed", "0"), 0, 100, scope="ring", key=current_value("key", "0")
    )
    exposed = adjacent & (draw < arg("chance"))
    status_type = T.choice(["susceptible", "active", "recovered"])
    node = Machine(
        name="Node",
        constants={},
        fields={"status": state_field(status_type, "susceptible")},
        commands={
            "start": Command(
                {"initial": status_type}, (assign("status", arg("initial")),)
            ),
            "tick": Command(
                {
                    "left": T.integer(),
                    "right": T.integer(),
                    "statuses": T.sequence(status_type),
                    "chance": T.integer(minimum=0, maximum=100),
                },
                (
                    assign(
                        "status",
                        choose(
                            state == "active",
                            "recovered",
                            choose((state == "susceptible") & exposed, "active", state),
                        ),
                    ),
                ),
            ),
        },
        view={
            "status": state,
            "active": choose(state == "active", 1, 0),
            "recovered": choose(state == "recovered", 1, 0),
        },
        complete_when=state != "active",
    )
    n = 12
    members = [
        {
            "initial": "active" if i == 0 else "susceptible",
            "left": (i - 1) % n,
            "right": (i + 1) % n,
        }
        for i in range(n)
    ]
    counts = Machine(
        name="Counts",
        constants={},
        fields={k: state_field(T.integer(), 0) for k in ("active", "recovered")},
        commands={
            "count": Command(
                {k: T.sequence(T.integer()) for k in ("active", "recovered")},
                tuple(
                    assign(k, reduce("sum", arg(k))) for k in ("active", "recovered")
                ),
            )
        },
        view={k: field(k) for k in ("active", "recovered")},
    )
    count = Call(
        "totals", "count", {k: Views("nodes", k) for k in ("active", "recovered")}
    )
    return Simulation(
        machines={"nodes": Population(node, members=members), "totals": counts},
        setup=[Each("nodes", "start", {"initial": Member("initial")}), count],
        schedule=[
            Each(
                "nodes",
                "tick",
                {
                    "statuses": Views("nodes", "status"),
                    "left": Member("left"),
                    "right": Member("right"),
                    "chance": Param("chance"),
                },
            ),
            count,
        ],
        parameters={"chance": 50},
        until=Complete("nodes"),
        max_rounds=n,
        record={k: View("totals", k) for k in ("active", "recovered")},
    )


def market():
    """Firm maximizes A sqrt(L) - wL. Household owns it and values c*(T-L).

    The good is the numeraire. Bisect the wage on [0.1, 8] and test both
    markets at the same quoted wage. A round is a trial price, not a trade.
    """
    positive = T.number(minimum=0.000001)
    w = arg("wage")
    output = arg("productivity") * arg("productivity") / (w * 2)
    firm = Machine(
        name="Firm",
        constants={},
        fields={k: state_field(T.number(), 0.0) for k in ("jobs", "output", "profit")},
        commands={
            "plan": Command(
                {"wage": positive, "productivity": positive},
                (
                    assign("jobs", output / (w * 2)),
                    assign("output", output),
                    assign("profit", output / 2),
                ),
            )
        },
        view={k: field(k) for k in ("jobs", "output", "profit")},
    )
    endowment = arg("endowment")
    desired = (endowment - arg("profit") / w) / 2
    hours = choose(desired > 0, desired, 0.0)
    household = Machine(
        name="Household",
        constants={},
        fields={k: state_field(T.number(), 0.0) for k in ("hours", "demand")},
        commands={
            "plan": Command(
                {"wage": positive, "profit": T.number(), "endowment": positive},
                (
                    assign("hours", hours),
                    assign("demand", hours * w + arg("profit")),
                ),
            )
        },
        view={k: field(k) for k in ("hours", "demand")},
    )
    price = (field("lo") + field("hi")) / 2
    gap = arg("jobs") - arg("hours")
    auctioneer = Machine(
        name="Auctioneer",
        constants={},
        fields={
            k: state_field(T.number(), v)
            for k, v in {
                "lo": 0.1,
                "hi": 8.0,
                "wage": 0.0,
                "labor_gap": 1.0,
                "goods_gap": 1.0,
            }.items()
        },
        commands={
            "adjust": Command(
                {k: T.number() for k in ("jobs", "hours", "output", "demand")},
                (
                    assign("wage", price),
                    assign("lo", choose(gap > 0, price, field("lo"))),
                    assign("hi", choose(gap > 0, field("hi"), price)),
                    assign("labor_gap", gap),
                    assign("goods_gap", arg("demand") - arg("output")),
                ),
            )
        },
        view={
            "quote": price,
            "wage": field("wage"),
            "labor_gap": field("labor_gap"),
            "goods_gap": field("goods_gap"),
        },
        complete_when=(expr("absolute", field("labor_gap")) < 1e-7)
        & (expr("absolute", field("goods_gap")) < 1e-7),
    )
    quote = View("auctioneer", "quote")
    quantities = {
        "jobs": View("firm", "jobs"),
        "hours": View("household", "hours"),
        "demand": View("household", "demand"),
        "output": View("firm", "output"),
    }
    return Simulation(
        machines={"firm": firm, "household": household, "auctioneer": auctioneer},
        schedule=[
            Call(
                "firm", "plan", {"wage": quote, "productivity": Param("productivity")}
            ),
            Call(
                "household",
                "plan",
                {
                    "wage": quote,
                    "profit": View("firm", "profit"),
                    "endowment": Param("endowment"),
                },
            ),
            Call("auctioneer", "adjust", quantities),
        ],
        parameters={"productivity": 1.0, "endowment": 1.0},
        until=Complete("auctioneer"),
        max_rounds=60,
        record={
            **quantities,
            **{k: View("auctioneer", k) for k in ("wage", "labor_gap", "goods_gap")},
        },
    )
