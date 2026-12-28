"""Sequential moves with immediate transfers and vacancy reuse."""

from random import Random

from edsl.sharedstate import (
    Call,
    Command,
    Each,
    Machine,
    Member,
    Param,
    Population,
    Simulation,
    Sweep,
    View,
    Views,
    arg,
    assign,
    choose,
    constant,
    field,
    fold,
    local,
    put,
    reduce,
    state_field,
    when,
)
from edsl.sharedstate import (
    StateType as T,
)

from .common import bind, each, ids, neighbors, pick, select, shuffled, world


def boltzmann_wealth_model(n=100, width=10, height=10, *, rounds=10, seed=1):
    if n < 1 or width * height < 2:
        raise ValueError("Need agents and at least two cells")
    keys = ids(n)
    near = {str(i): list(map(str, x)) for i, x in enumerate(neighbors(width, height))}
    positions = dict(zip(keys, Random(seed).choices(list(near), k=n)))
    i = arg("id")
    money, cell = field("wealth"), field("cell")
    dest = pick(constant("near").get(cell.indexed_get(i)), "walk")
    mates = select(
        constant("ids"),
        "other",
        (local("other") != i) & (cell.indexed_get(local("other")) == local("dest")),
    )
    recipient = bind(
        choose(
            (money.indexed_get(i) > 0) & (local("mates").length() > 0),
            pick(local("mates"), "gift"),
            i,
        ),
        dest=dest,
        mates=mates,
    )
    # Moving and giving are one transaction. The same keyed draws identify the recipient.
    ranked = reduce(
        "sort_records", each(money.values(), "x", {"w": local("x")}), fields=["w"]
    )
    a = local("a")
    weighted = fold(
        ranked,
        {"k": n, "s": 0},
        item="v",
        accumulator="a",
        body={"k": a.get("k") - 1, "s": a.get("s") + local("v").get("w") * a.get("k")},
    )
    gini = weighted.get("s") * (-2) / (n * n) + (1 + 1 / n)
    return world(
        "Exchange",
        dict(wealth=dict.fromkeys(keys, 1), cell=positions),
        {
            "walk": Command(
                {"id": T.text()},
                (
                    put("cell", i, dest),
                    when(recipient != i, put("wealth", i, money.indexed_get(i) - 1)),
                    when(
                        recipient != i,
                        put("wealth", recipient, money.indexed_get(recipient) + 1),
                    ),
                ),
            )
        },
        dict(wealth=money, cell=cell, gini=gini),
        [Sweep("world", "walk", View("world", "order"))],
        rounds,
        seed,
        constants=dict(ids=keys, near=near),
        extra_views={"order": shuffled(constant("ids"), "turn")},
    )


def schelling(
    width=20,
    height=20,
    density=0.8,
    minority_pc=0.5,
    homophily=0.4,
    radius=1,
    *,
    rounds=10,
    seed=1,
    initial=None
):
    """Residents decide in parallel. The housing ledger processes requests serially."""
    rng = Random(seed)
    near = {
        str(i): list(map(str, x))
        for i, x in enumerate(neighbors(width, height, radius=radius))
    }
    if initial is None:
        initial = [
            int(rng.random() < minority_pc) if rng.random() < density else -1
            for _ in near
        ]
    board = dict(zip(near, initial, strict=True))
    if not all(x in (-1, 0, 1) for x in initial):
        raise ValueError("Use -1 for vacancy and 0 or 1 for group")
    people = [s for s in near if board[s] != -1]
    empty = [s for s in near if board[s] == -1]
    group = {s: board[s] for s in people}
    city = field("board")
    i = arg("id")
    dest = pick(field("empty"), "vacancy")
    src = field("address").get(i)
    moves = [
        put("board", dest, constant("groups").get(i)),
        put("board", src, -1),
        put("address", i, dest),
        assign("empty", field("empty").removed(dest).appended(src)),
    ]
    ledger = Machine(
        "Housing",
        dict(cells=board, groups=group, people=people, near=near),
        dict(
            board=state_field(T.map(), constant("cells")),
            address=state_field(T.map(), {s: s for s in people}),
            empty=state_field(T.sequence(), empty),
            requests=state_field(T.sequence(), []),
        ),
        dict(
            collect=Command(
                {"requests": T.sequence()},
                (assign("requests", select(arg("requests"), "r", local("r") != "")),),
            ),
            relocate=Command(
                {"id": T.text()},
                tuple(when(field("empty").length() > 0, m) for m in moves),
            ),
        ),
        dict(
            board=city,
            address=field("address"),
            neighbors=constant("near"),
            order=shuffled(field("requests"), "housing"),
            happy=field("requests").length() * (-1) + len(people),
            settled=field("requests").length() == 0,
        ),
    )
    n = local("n")
    around = arg("neighbors").indexed_get(arg("address").get(i))
    occupied = select(around, "n", arg("board").indexed_get(n) != -1)
    same = select(local("occupied"), "n", arg("board").indexed_get(n) == arg("group"))
    count = local("occupied").length()
    similarity = bind(choose(count > 0, same.length() / count, 0.0), occupied=occupied)
    resident = Machine(
        "Resident",
        {},
        dict(request=state_field(T.text(), "")),
        dict(
            decide=Command(
                dict(
                    id=T.text(),
                    group=T.integer(),
                    board=T.map(),
                    address=T.map(),
                    neighbors=T.map(),
                    threshold=T.number(minimum=0, maximum=1),
                ),
                (assign("request", choose(similarity < arg("threshold"), i, "")),),
            )
        ),
        dict(request=field("request")),
    )
    machines = {"city": ledger}
    if people:
        machines["residents"] = Population(
            resident, members=[dict(id=s, group=group[s]) for s in people]
        )
        decide = [
            Each(
                "residents",
                "decide",
                dict(
                    id=Member("id"),
                    group=Member("group"),
                    threshold=Param("homophily"),
                    **{k: View("city", k) for k in ("board", "address", "neighbors")}
                ),
            ),
            Call("city", "collect", {"requests": Views("residents", "request")}),
        ]
    else:
        decide = [Call("city", "collect", {"requests": []})]
    return Simulation(
        machines,
        [Sweep("city", "relocate", View("city", "order")), *decide],
        rounds,
        setup=decide,
        parameters={"homophily": homophily} if people else {},
        until=View("city", "settled"),
        record={k: View("city", k) for k in ("board", "address", "happy")},
        seed=seed,
    )
