"""Fixed populations. Neighborhood reads and updates all run in the compiled loop."""

from random import Random

from edsl.sharedstate import (
    Command,
    Each,
    Gather,
    Machine,
    Member,
    Param,
    Population,
    Simulation,
    Views,
    arg,
    assign,
    choose,
    expr,
    field,
    local,
    state_field,
    when,
)
from edsl.sharedstate import (
    StateType as T,
)

from .common import best, bind, chance, each, neighbors, select, total


def conways_game_of_life(
    width=50, height=50, initial_fraction_alive=0.2, *, seed=1, rounds=10, initial=None
):
    rng = Random(seed)
    if initial is None:
        initial = [
            int(rng.random() < initial_fraction_alive) for _ in range(width * height)
        ]
    if len(initial) != width * height or any(x not in (0, 1) for x in initial):
        raise ValueError("Expected one binary state per cell")
    rows = [
        dict(near=n, alive=int(x))
        for n, x in zip(neighbors(width, height, torus=True), initial, strict=True)
    ]
    live = field("alive")
    count = total(arg("near"))
    cell = Machine(
        "Cell",
        {},
        {"alive": state_field(T.integer(), 0)},
        {
            "init": Command({"x": T.integer()}, (assign("alive", arg("x")),)),
            "step": Command(
                {"near": T.sequence(T.integer())},
                (assign("alive", choose(count == 3, 1, choose(count == 2, live, 0))),),
            ),
        },
        {"alive": live},
    )
    return Simulation(
        {"cells": Population(cell, members=rows)},
        [Each("cells", "step", {"near": Gather("cells", "alive", "near")})],
        rounds,
        setup=[Each("cells", "init", {"x": Member("alive")})],
        record={"alive": Views("cells", "alive")},
        seed=seed,
    )


def pd_grid(
    width=50,
    height=50,
    activation_order="Random",
    payoff=None,
    torus=True,
    *,
    seed=1,
    rounds=10,
    initial=None
):
    """Cumulative payoffs. Ties follow neighborhood order with self last."""
    mode = {
        "Sequential": "sequential",
        "Random": "random",
        "Simultaneous": "simultaneous",
    }[activation_order]
    rng = Random(seed)
    if initial is None:
        initial = [rng.choice("CD") for _ in range(width * height)]
    rows = [
        dict(near=n, move=x)
        for n, x in zip(neighbors(width, height, torus=torus), initial, strict=True)
    ]
    pay = (
        payoff
        if payoff is not None
        else {("C", "C"): 1, ("C", "D"): 0, ("D", "C"): 1.6, ("D", "D"): 0}
    )
    move, score = field("move"), field("score")
    player = {"move": move, "score": score}
    winner = best(arg("near").appended(player), "peer", local("peer").get("score")).get(
        "move"
    )

    def reward(action):
        def against(a):
            return choose(local("other").get("move") == "C", pay[a, "C"], pay[a, "D"])

        return total(
            each(
                arg("near"), "other", choose(action == "C", against("C"), against("D"))
            )
        )

    strategy = T.choice(["C", "D"])
    near = {"near": T.sequence()}
    agent = Machine(
        "Player",
        {},
        {"move": state_field(strategy, "C"), "score": state_field(T.number(), 0)},
        {
            "init": Command({"x": strategy}, (assign("move", arg("x")),)),
            "score": Command(near, (assign("score", score + reward(move)),)),
            "choose": Command(near, (assign("move", winner),)),
            "play": Command(
                near,
                (
                    assign("move", winner),
                    assign(
                        "score", score + bind(reward(local("chosen")), chosen=winner)
                    ),
                ),
            ),
        },
        {"player": player, "move": move, "score": score},
    )

    def phase(command):
        return Each(
            "players", command, {"near": Gather("players", "player", "near")}, mode=mode
        )

    steps = (
        [phase("choose"), phase("score")] if mode == "simultaneous" else [phase("play")]
    )
    return Simulation(
        {"players": Population(agent, members=rows)},
        steps,
        rounds,
        setup=[Each("players", "init", {"x": Member("move")}), phase("score")],
        record={k: Views("players", k) for k in ("move", "score")},
        seed=seed,
    )


def virus_on_network(
    num_nodes=10,
    avg_node_degree=3,
    initial_outbreak_size=1,
    virus_spread_chance=0.4,
    virus_check_frequency=0.4,
    recovery_chance=0.3,
    gain_resistance_chance=0.5,
    *,
    seed=1,
    rounds=10,
    edges=None,
    infected=None
):
    """Two phases on a computer network. 0 susceptible, 1 infected, 2 resistant."""
    rng = Random(seed)
    p = avg_node_degree / max(1, num_nodes - 1)
    if edges is None:
        edges = [
            (i, j)
            for i in range(num_nodes)
            for j in range(i + 1, num_nodes)
            if rng.random() < p
        ]
    links = [set() for _ in range(num_nodes)]
    for i, j in edges:
        if not 0 <= i < num_nodes or not 0 <= j < num_nodes or i == j:
            raise ValueError("Invalid edge")
        links[i].add(j)
        links[j].add(i)
    if infected is None:
        infected = rng.sample(range(num_nodes), min(num_nodes, initial_outbreak_size))
    rows = [dict(near=sorted(n), state=int(i in infected)) for i, n in enumerate(links)]
    state = field("state")
    rate = T.number(minimum=0, maximum=1)
    count = select(arg("near"), "x", local("x") == 1).length()
    # Probability of escaping every independent exposure.
    escape = expr("power", arg("spread") * (-1) + 1.0, count)
    node = Machine(
        "Node",
        {},
        {"state": state_field(T.integer(), 0)},
        {
            "init": Command({"x": T.integer()}, (assign("state", arg("x")),)),
            "spread": Command(
                {"spread": rate, "near": T.sequence(T.integer())},
                (when((state == 0) & ~chance("exposure", escape), assign("state", 1)),),
            ),
            "recover": Command(
                {"check": rate, "recovery": rate, "resistance": rate},
                (
                    when(
                        (state == 1)
                        & chance("check", arg("check"))
                        & chance("recovery", arg("recovery")),
                        assign(
                            "state",
                            choose(chance("resistance", arg("resistance")), 2, 0),
                        ),
                    ),
                ),
            ),
        },
        {"state": state},
    )
    return Simulation(
        {"nodes": Population(node, members=rows)},
        [
            Each(
                "nodes",
                "spread",
                {"near": Gather("nodes", "state", "near"), "spread": Param("spread")},
            ),
            Each(
                "nodes",
                "recover",
                {k: Param(k) for k in ("check", "recovery", "resistance")},
            ),
        ],
        rounds,
        setup=[Each("nodes", "init", {"x": Member("state")})],
        record={"state": Views("nodes", "state")},
        parameters=dict(
            spread=virus_spread_chance,
            check=virus_check_frequency,
            recovery=recovery_chance,
            resistance=gain_resistance_chance,
        ),
        seed=seed,
    )
