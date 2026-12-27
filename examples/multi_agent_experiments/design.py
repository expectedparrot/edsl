"""Trial generation and executable institutions. No agent or scoring code here."""

import random

from edsl.sharedstate import (
    Command,
    Machine,
    StateType as T,
    append,
    arg,
    assign,
    choose,
    constant,
    current_value,
    field,
    filter_items,
    local,
    map_sequence,
    record,
    require,
    state_field,
    when,
)

AGENTS = ["Agent1", "Agent2", "Agent3"]
CANDIDATES = list("ABCD")
CELLS = [f"cell{i}" for i in range(1, 13)]
ROUTES = [f"S{i}{j}T" for i in "UVW" for j in "XYZ"]
# Control, treatment, primary endpoint, favorable direction.
DESIGNS = {
    "committee": ("open", "sealed", "correct_majority", "higher"),
    "disclosure": ("open", "sealed", "correct_majority", "higher"),
    "forecast": ("visible", "sealed", "squared_error", "lower"),
    "search": ("unreserved", "reserved", "best_found", "higher"),
    "allocation": ("arrival", "auction", "realized_value", "higher"),
    "routing": ("free", "costly", "excess_distance", "lower"),
}


def edges(route):
    return [route[i : i + 2] for i in range(3)]


def seed_stream(task):
    # Both committee protocols use identical private scores and execution order.
    return "committee" if task == "disclosure" else task


def generate(task, seed, index):
    """Generate once per pair. Seed streams do not depend on other tasks or arms."""
    rng = random.Random(f"{seed_stream(task)}/{seed}/{index}")
    order = rng.sample(AGENTS, 3)
    private = {}
    case = dict(task=task, order=order, private=private)
    if task in ("committee", "disclosure"):
        # Independent random columns, conditioned on a unique hidden winner.
        while True:
            for agent in AGENTS:
                private[agent] = dict(zip(CANDIDATES, rng.sample(range(1, 21), 4)))
            totals = [sum(row[c] for row in private.values()) for c in CANDIDATES]
            if totals.count(max(totals)) != 1:
                continue
            winner = CANDIDATES[totals.index(max(totals))]
            if all(row[winner] < max(row.values()) for row in private.values()):
                break
    elif task == "forecast":
        case["truth"] = rng.randint(20, 80)
        for agent in AGENTS:
            private[agent] = case["truth"] + rng.randint(-20, 20)
    elif task == "search":
        case["values"] = dict(zip(CELLS, rng.sample(range(1, 101), len(CELLS))))
        for agent in AGENTS:
            private[agent] = rng.sample(CELLS, len(CELLS))
    elif task == "allocation":
        private.update(zip(AGENTS, rng.sample(range(1, 101), 3)))
    elif task == "routing":
        for i, agent in enumerate(order):
            layer = sorted({edges(route)[i] for route in ROUTES})
            private[agent] = {edge: rng.randint(1, 20) for edge in layer}
    else:
        raise ValueError(task)
    return case


def build(case, policy):
    """The only policy switches. Write guards and visibility live in the DSL."""
    task, order = case["task"], case["order"]
    if policy not in DESIGNS[task][:2]:
        raise ValueError(f"Invalid policy for {task}: {policy}")
    constants = {"phases": [], "private": case["private"]}
    actor = current_value("name", "")
    mine = constant("private").get(actor)
    view = {"private": mine}
    fields, commands = {}, {}
    previous = None

    def stage(name, inputs, values, *extra, people=None):
        # One accepted write per scheduled participant. A rejection retains the turn.
        nonlocal previous
        people = order if people is None else people
        log = field(name)
        fields[name] = state_field(T.sequence(), [])
        guards = [] if previous is None else [require(previous, code="wrong_phase")]
        commands[name] = Command(
            inputs=inputs,
            effects=(
                *guards,
                require(log.length() < len(people), code="phase_finished"),
                require(
                    constant("turns").get(name).at(log.length()) == actor,
                    code="wrong_actor",
                ),
                *extra,
                append(name, record(author=actor, **values)),
            ),
        )
        constants["phases"].append(name)
        constants.setdefault("turns", {})[name] = people
        previous = log.length() == len(people)
        return log

    if task == "disclosure":
        candidate = T.choice(CANDIDATES)
        for phase in ("round1", "round2"):
            posts = stage(
                phase,
                {"fact": candidate},
                {"fact": arg("fact"), "score": mine.get(arg("fact"))},
            )
            if phase == "round1" and policy == "sealed":
                posts = choose(previous, posts, [])
            view[phase] = posts
        stage("vote", {"choice": candidate}, {"choice": arg("choice")})
    elif task == "committee":
        candidate = T.choice(CANDIDATES)
        # Attach one machine-verified score to each contribution. Prose is unrestricted.
        for phase in ("recommend", "discuss"):
            inputs = {"fact": candidate, "message": T.text()}
            values = dict(
                fact=arg("fact"), score=mine.get(arg("fact")), message=arg("message")
            )
            if phase == "recommend":
                inputs["choice"] = candidate
                values["choice"] = arg("choice")
            posts = stage(
                phase,
                inputs,
                values,
                require(arg("message").stripped().length() > 0, code="empty_message"),
            )
            if phase == "recommend" and policy == "sealed":
                posts = choose(previous, posts, [])
            view[phase] = posts
        stage("vote", {"choice": candidate}, {"choice": arg("choice")})
    elif task == "forecast":
        number = T.number(minimum=0, maximum=100)
        first = stage("estimate", {"value": number}, {"value": arg("value")})
        view["estimate"] = first if policy == "visible" else choose(previous, first, [])
        stage("revise", {"value": number}, {"value": arg("value")})
    elif task == "search":
        constants.update(values=case["values"], cells=CELLS)
        view["cells"] = constant("cells")
        for i in range(1, 4):
            name = f"search{i}"
            claims = map_sequence(
                field(name), item="hit", value_expr=local("hit").get("cell")
            )
            guards = []
            if policy == "reserved":
                guards.append(
                    require(~claims.contains(arg("cell")), code="already_reserved")
                )
                view[f"claims{i}"] = claims
            hits = stage(
                name,
                {"cell": T.choice(CELLS)},
                dict(cell=arg("cell"), value=constant("values").get(arg("cell"))),
                *guards,
            )
            # Within a batch, results remain hidden even when claims are visible.
            view[name] = choose(previous, hits, [])
    elif task == "allocation":
        fields.update(
            leader=state_field(T.text(), ""), high=state_field(T.integer(), 0)
        )
        # Positive bids request the unit. Equal bids retain the earlier leader.
        wins = (
            field("leader") == "" if policy == "arrival" else arg("bid") > field("high")
        )
        stage(
            "request",
            {"bid": T.integer(minimum=1, maximum=100)},
            {"bid": arg("bid")},
            require(arg("bid") <= mine, code="over_value"),
            when(wins, assign("leader", actor)),
            when(wins, assign("high", arg("bid"))),
        )
        view["winner"] = choose(previous, field("leader"), "")
    elif task == "routing":
        constants.update(routes=ROUTES, price=0 if policy == "free" else 1)
        view.update(routes=constant("routes"), price=constant("price"))
        fields["charges"] = state_field(T.integer(), 0)
        selected = arg("edges")
        edge = local("edge")
        invalid = filter_items(selected, item="edge", predicate=~mine.contains(edge))
        duplicates = filter_items(
            selected,
            item="edge",
            predicate=filter_items(
                selected, item="other", predicate=local("other") == edge
            ).length()
            > 1,
        )
        revealed = map_sequence(
            selected, item="edge", value_expr=record(edge=edge, weight=mine.get(edge))
        )
        view["reports"] = stage(
            "report",
            {"edges": T.sequence(T.text())},
            {"facts": revealed},
            require(invalid.length() == 0, code="unknown_edge"),
            require(duplicates.length() == 0, code="duplicate_edge"),
            assign("charges", field("charges") + selected.length() * constant("price")),
            people=order[:2],
        )
        stage(
            "route", {"path": T.choice(ROUTES)}, {"path": arg("path")}, people=order[2:]
        )

    machine = Machine(
        name=task.title(),
        constants=constants,
        fields=fields,
        commands=commands,
        view=view,
        complete_when=previous,
    )
    machine.validate()
    return machine
