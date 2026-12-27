"""One paid-search market. EDSL authors the plan, typed Rust runs it.

    python -m edsl.examples.shared_state.job_search

Search and applications happen just once. Matching rounds resolve competing
offers without charging for search again. All random draws are in the plan.
"""

from pathlib import Path
import subprocess

from edsl.sharedstate import (
    Call,
    Command,
    Complete,
    Each,
    Machine,
    Param,
    Population,
    Simulation,
    StateType as T,
    View,
    Views,
    arg,
    assign,
    choose,
    constant,
    current_value,
    expr,
    field,
    filter_items,
    fold,
    let,
    local,
    map_sequence,
    reduce,
    splitmix_integer,
    splitmix_shuffle,
    state_field,
    take,
)


def uniform(scope):
    return (
        splitmix_integer(
            current_value("seed"), 0, 1_000_000, scope=scope, key=current_value("key")
        )
        / 1_000_000.0
    )


def vector(dimensions, role):
    return [uniform(f"{role}.{k}") for k in range(dimensions)]


def with_bid(output, body):
    """Bind output, wage and perceived chance of winning in a DSL expression.

    Each of k expected rivals is believed to offer a uniform employer
    margin on [0, B]. Maximize (w-r) * min(1, (y-w)/B)^k over r <= w <= y.
    Below reservation productivity there is no feasible profitable bid.
    """
    y, r, bound = local("y"), field("reserve"), arg("bound")
    wage = r + (y - r) / (arg("rivals") + 1.0)
    wage = choose(y <= r, r, choose(y - wage > bound, y - bound, wage))
    chance = choose(
        y <= r,
        0.0,
        expr("power", expr("minimum", (y - local("w")) / bound, 1.0), arg("rivals")),
    )
    return let("y", output, let("w", wage, let("p", chance, body)))


def seeker(jobs, dimensions):
    # Unseen task coordinates have mean 1/2. Use a representative job
    # to price an additional draw, with at most one wage earned per worker.
    j, wage, p = local("j"), local("w"), local("p")
    net = wage - field("reserve")
    marginal = expr("power", choose(j == 0, 1.0, p * -1.0 + 1.0), j) * p * net
    count = with_bid(
        reduce("sum", field("skills")) * 0.5,
        filter_items(
            constant("jobs"), item="j", predicate=marginal > field("fee") + arg("price")
        ).length(),
    )
    shuffled = splitmix_shuffle(
        constant("jobs"),
        seed=current_value("seed"),
        scope="listings",
        key=current_value("key"),
    )

    # Only purchased job IDs are evaluated. The application fee is sunk
    # whether the worker wins or loses. Each application is evaluated alone.
    def term(k):
        return field("skills").at(k) * local("tasks").at(k)

    output = term(0)
    for k in range(1, dimensions):
        output = output + term(k)
    quote = with_bid(
        output,
        dict(
            worker=current_value("index"),
            job=j,
            output=local("y"),
            wage=wage,
            margin=local("y") - wage,
            chance=p,
            gain=p * net - field("fee"),
        ),
    )
    quotes = map_sequence(
        field("sample"), item="j", value_expr=let("tasks", arg("tasks").at(j), quote)
    )
    bids = filter_items(
        field("quotes"), item="q", predicate=local("q").get("gain") > 0.0
    )

    # Every employer repeats its held offer until rejected. Retain just the
    # best live offer. Lower job index wins an exact tie.
    b, best = local("b"), local("best")
    offered = arg("offers").at(b.get("job")) == current_value("index")
    better = (b.get("wage") > best.get("wage")) | (
        (b.get("wage") == best.get("wage")) & (b.get("job") < best.get("job"))
    )
    hold = fold(
        bids,
        dict(job=-1, wage=0.0),
        item="b",
        accumulator="best",
        body=choose(offered & better, dict(job=b.get("job"), wage=b.get("wage")), best),
    )
    beliefs = {"rivals": T.integer(minimum=1), "bound": T.number(minimum=0.000001)}
    return Machine(
        "Seeker",
        {"jobs": list(range(jobs))},
        fields={
            "skills": state_field(T.sequence(T.number()), []),
            "reserve": state_field(T.number(), 0.0),
            "fee": state_field(T.number(), 0.0),
            "sample": state_field(T.sequence(T.integer()), []),
            "quotes": state_field(T.sequence(T.any()), []),
            "held": state_field(T.integer(), -1),
        },
        commands={
            "enter": Command(
                {},
                (
                    assign("skills", vector(dimensions, "skill")),
                    assign("reserve", uniform("reserve") * 0.35 + 0.10),
                    assign("fee", uniform("fee") * 0.09 + 0.04),
                ),
            ),
            "buy": Command(
                {**beliefs, "price": T.number(minimum=0.0)},
                (assign("sample", take(shuffled, count)),),
            ),
            "consider": Command(
                {**beliefs, "tasks": T.sequence(T.sequence(T.number()))},
                (assign("quotes", quotes),),
            ),
            "respond": Command(
                {"offers": T.sequence(T.integer())}, (assign("held", hold.get("job")),)
            ),
        },
        view={
            "bids": bids,
            "held": field("held"),
            "profile": {
                k: field(k) for k in ("skills", "reserve", "fee", "sample", "quotes")
            },
        },
    )


def employer(dimensions):
    candidates = filter_items(
        arg("bids"), item="b", predicate=local("b").get("job") == current_value("index")
    )
    ordered = reduce(
        "sort_records",
        candidates,
        fields=["margin", "worker"],
        descending=[True, False],
    )
    ranking = map_sequence(ordered, item="bid", value_expr=local("bid").get("worker"))
    cursor, pool = field("cursor"), field("pool")
    offer = choose(cursor < pool.length(), pool.at(cursor), -1)
    accepted = (offer >= 0) & (arg("held").at(offer) == current_value("index"))
    return Machine(
        "Employer",
        {},
        fields={
            "tasks": state_field(T.sequence(T.number()), []),
            "pool": state_field(T.sequence(T.integer()), []),
            "cursor": state_field(T.integer(), 0),
            "hire": state_field(T.integer(), -1),
        },
        commands={
            "post": Command({}, (assign("tasks", vector(dimensions, "task")),)),
            "rank": Command({"bids": T.sequence(T.any())}, (assign("pool", ranking),)),
            "settle": Command(
                {"held": T.sequence(T.integer())},
                (
                    assign("hire", choose(accepted, offer, -1)),
                    assign(
                        "cursor", choose((offer >= 0) & ~accepted, cursor + 1, cursor)
                    ),
                ),
            ),
        },
        view={
            "offer": offer,
            **{k: field(k) for k in ("tasks", "pool", "hire", "cursor")},
        },
        complete_when=(field("hire") >= 0) | (cursor >= pool.length()),
    )


def job_search(workers=100, jobs=20, dimensions=5, seed=42):
    if any(type(n) is not int or n <= 0 for n in (workers, jobs, dimensions)):
        raise ValueError("Population sizes and vector length must be positive integers")
    # The board routes submitted bids. It has no decision rule of its own.
    flat = fold(
        arg("lists"),
        [],
        item="row",
        accumulator="all",
        body=local("all") + local("row"),
    )
    board = Machine(
        "Board",
        {},
        {"bids": state_field(T.sequence(T.any()), [])},
        {
            "collect": Command(
                {"lists": T.sequence(T.sequence(T.any()))}, (assign("bids", flat),)
            )
        },
        {"bids": field("bids")},
    )
    beliefs = {"rivals": Param("rivals"), "bound": Param("bound")}
    return Simulation(
        machines={
            "workers": Population(seeker(jobs, dimensions), n=workers),
            "jobs": Population(employer(dimensions), n=jobs),
            "board": board,
        },
        parameters={"price": 0.0125, "rivals": 2, "bound": 1.4},
        seed=seed,
        setup=[
            Each("workers", "enter", {}),
            Each("jobs", "post", {}),
            Each("workers", "buy", {**beliefs, "price": Param("price")}),
            Each("workers", "consider", {**beliefs, "tasks": Views("jobs", "tasks")}),
            Call("board", "collect", {"lists": Views("workers", "bids")}),
            Each("jobs", "rank", {"bids": View("board", "bids")}),
        ],
        schedule=[
            Each("workers", "respond", {"offers": Views("jobs", "offer")}),
            Each("jobs", "settle", {"held": Views("workers", "held")}),
        ],
        until=Complete("jobs"),
        max_rounds=workers * jobs + 1,
        history=False,
        record={
            "workers": Views("workers", "profile"),
            "tasks": Views("jobs", "tasks"),
            "rankings": Views("jobs", "pool"),
            "hires": Views("jobs", "hire"),
            "placements": Views("workers", "held"),
            "declined": Views("jobs", "cursor"),
        },
    )


def main():
    root = Path("artifacts/job_search")
    root.mkdir(parents=True, exist_ok=True)
    plan = job_search()
    (root / "plan.json").write_text(plan.to_json(), encoding="utf-8")
    compiled = plan.compile(optimize=True)
    if not compiled.is_typed:
        raise RuntimeError("Expected typed Rust execution")
    binary = compiled.build()
    result = subprocess.run(
        [binary, "--require-typed", "--workers", "1", "--timing"],
        check=True,
        stdout=subprocess.PIPE,
    )
    (root / "results.json").write_bytes(result.stdout)


if __name__ == "__main__":
    main()
