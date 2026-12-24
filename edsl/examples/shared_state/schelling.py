"""Two-group Schelling model. Persistent residents decide, sites exchange occupants."""

from random import Random

from edsl import Agent, AgentList
from edsl.sharedstate import (
    Call,
    Command,
    Complete,
    Each,
    Gather,
    Lookup,
    Machine,
    Member,
    NeuralNetwork,
    Pair,
    Param,
    Population,
    Simulation,
    StateType as T,
    View,
    Views,
    arg,
    assign,
    choose,
    current_value,
    field,
    reduce,
    state_field,
)


def neighbors(i, side):
    """Moore neighborhood with bounded edges and no wrapping."""
    r, c = divmod(i, side)
    return [
        y * side + x
        for y in range(max(0, r - 1), min(side, r + 2))
        for x in range(max(0, c - 1), min(side, c + 2))
        if (y, x) != (r, c)
    ]


def personas(side=50, vacancies=250, seed=42):
    """Assign two equally sized groups to distinct starting cells."""
    n = side**2 - vacancies
    if side < 2 or not 0 < vacancies < side**2 or n % 2:
        raise ValueError("Need at least one vacancy and an even, positive population")
    cells = list(range(side**2))
    Random(seed).shuffle(cells)
    return AgentList(
        [
            Agent(
                name=f"{group}{j+1:04d}",
                traits={"group": group, "cell": cells[g * (n // 2) + j]},
            )
            for g, group in enumerate(("A", "B"))
            for j in range(n // 2)
        ]
    )


def _resident(policy=None):
    """A person keeps the same machine, preferences and group across moves."""
    nearby = arg("neighbors")
    occupied = nearby.length() - reduce("count_equal", nearby, value="")
    same = reduce("count_equal", nearby, value=field("group"))
    initial = {
        "id": T.text(),
        "group": T.choice(["A", "B"]),
        "threshold": T.number(minimum=0, maximum=1),
    }
    fields = {
        "id": state_field(initial["id"], ""),
        "group": state_field(initial["group"], "A"),
        "threshold": state_field(initial["threshold"], 0.4),
        "same": state_field(T.integer(), 0),
        "occupied": state_field(T.integer(), 0),
    }
    observations = {"neighbors": T.sequence(T.text())}
    extra_views = {}
    if policy is None:
        # Strict inequality means a tie or an empty neighborhood is acceptable.
        fields["move"] = state_field(T.boolean(), False)
        decision = (assign("move", same < occupied * field("threshold")),)
        wants = field("move")
    else:
        if not isinstance(policy, NeuralNetwork) or policy.layers[-1].units != 1:
            raise ValueError("Expected a single-output NeuralNetwork for residents")
        initial["cutoff"] = T.number()
        fields["cutoff"] = state_field(T.number(), 0.5)
        fields["score"] = state_field(T.number(), 0.0)
        features = {
            "same": same,
            "occupied": occupied,
            "threshold": field("threshold"),
            "same_share": choose(occupied > 0, same / occupied, 0.0),
        }
        memory = ()
        if "previous_moves" in policy.inputs:
            # Losing the vacancy lottery is not a move. Detect address changes.
            observations["address"] = T.integer()
            fields["address"] = state_field(T.integer(), -1)
            fields["previous_moves"] = state_field(T.integer(), 0)
            moved = (field("address") >= 0) & (field("address") != arg("address"))
            count = field("previous_moves") + choose(moved, 1, 0)
            features["previous_moves"] = count
            memory = (
                assign("address", arg("address")),
                assign("previous_moves", count),
            )
            extra_views["previous_moves"] = field("previous_moves")
        if unknown := set(policy.inputs) - features.keys():
            raise ValueError(f"Unknown resident features: {sorted(unknown)}")
        score = policy.predict(**{k: features[k] for k in policy.inputs})
        decision = (assign("score", score), *memory)
        # Expose the score once for audits. The cutoff stays inside this resident.
        extra_views["score"] = field("score")
        wants = field("score") > field("cutoff")

    return Machine(
        name="Resident",
        constants={},
        fields=fields,
        commands={
            "initialize": Command(initial, tuple(assign(k, arg(k)) for k in initial)),
            "decide": Command(
                observations,
                (*decision, assign("same", same), assign("occupied", occupied)),
            ),
        },
        view={
            "id": field("id"),
            "move": wants,
            "unhappy": choose(wants, 1, 0),
            "same": field("same"),
            "occupied": field("occupied"),
            **extra_views,
        },
    )


def _site(*, report_address=False):
    """A fixed address reports its surroundings and relays the occupant's request."""
    person = T.record({"id": T.text(), "group": T.choice(["A", "B", ""])})
    resident = field("resident")
    vacant = resident.get("id") == ""
    return Machine(
        name="Site",
        constants={},
        fields={
            "resident": state_field(person, {"group": "", "id": ""}),
            "neighbors": state_field(T.sequence(T.text()), []),
            "request": state_field(T.optional(T.boolean()), None),
        },
        commands={
            "place": Command(
                {"resident": person},
                (assign("resident", arg("resident")), assign("request", None)),
            ),
            "observe": Command(
                {"neighbors": T.sequence(T.text())},
                (assign("neighbors", arg("neighbors")),),
            ),
            "relay": Command(
                {"request": T.optional(T.boolean())},
                (assign("request", arg("request")),),
            ),
        },
        view={
            "resident": resident,
            "id": resident.get("id"),
            **({"address": current_value("index", 0)} if report_address else {}),
            "occupant": choose(vacant, None, resident.get("id")),
            "group": resident.get("group"),
            "vacant": vacant,
            "neighbors": field("neighbors"),
            # EDSL equality maps a null or false request to false.
            "requested": field("request") == True,  # noqa: E712
        },
    )


def _statistics():
    keys = ("unhappy", "same", "occupied")
    return Machine(
        name="Statistics",
        constants={},
        fields={k: state_field(T.integer(), 0) for k in keys},
        commands={
            "measure": Command(
                {k: T.sequence(T.integer()) for k in keys},
                tuple(assign(k, reduce("sum", arg(k))) for k in keys),
            )
        },
        view={
            "unhappy": field("unhappy"),
            "similarity": choose(
                field("occupied") > 0, field("same") / field("occupied"), None
            ),
        },
        complete_when=field("unhappy") == 0,
    )


def schelling(
    *,
    side=50,
    vacancies=250,
    seed=42,
    threshold=0.4,
    max_rounds=100,
    roster=None,
    policy=None,
    cutoff=None,
):
    """Use the classic threshold rule or a frozen resident policy.

    With a policy, the resident requests a move if its score exceeds cutoff
    (default 0.5). Threshold is available as an input to the network.
    """
    resident = _resident(policy)
    parameters = {"threshold": threshold}
    if policy is not None:
        parameters["cutoff"] = 0.5 if cutoff is None else cutoff
    elif cutoff is not None:
        raise ValueError("cutoff requires a neural policy")
    track_moves = "address" in resident.commands["decide"].inputs
    if roster is None:
        roster = personas(side, vacancies, seed)
    sites = [
        {"neighbors": neighbors(i, side), "resident": {"id": "", "group": ""}}
        for i in range(side**2)
    ]
    people = []
    names = set()
    for agent in roster:
        group, cell = agent.traits["group"], agent.traits["cell"]
        if (
            not agent.name
            or agent.name in names
            or group not in ("A", "B")
            or type(cell) is not int
            or not 0 <= cell < len(sites)
            or sites[cell]["resident"]["id"]
        ):
            raise ValueError("Expected unique names and cells with group A or B")
        names.add(agent.name)
        person = {"id": agent.name, "group": group}
        people.append(person)
        sites[cell]["resident"] = person.copy()
    if not 0 < len(names) < len(sites):
        raise ValueError("A board needs both residents and vacancies")
    observe = Each(
        "sites", "observe", {"neighbors": Gather("sites", "group", "neighbors")}
    )
    decide = Each(
        "residents",
        "decide",
        {
            key: Lookup("sites", key, by="occupant", match="id")
            for key in resident.commands["decide"].inputs
        },
    )
    relay = Each(
        "sites",
        "relay",
        {"request": Lookup("residents", "move", by="id", match="occupant")},
    )
    measure = Call(
        "stats",
        "measure",
        {k: Views("residents", k) for k in ("unhappy", "same", "occupied")},
    )
    assess = [observe, decide, relay, measure]
    return Simulation(
        machines={
            "residents": Population(resident, members=people),
            "sites": Population(_site(report_address=track_moves), members=sites),
            "stats": _statistics(),
        },
        setup=[
            Each(
                "residents",
                "initialize",
                {
                    "id": Member("id"),
                    "group": Member("group"),
                    **{k: Param(k) for k in parameters},
                },
            ),
            Each("sites", "place", {"resident": Member("resident")}),
            *assess,
        ],
        schedule=[
            Pair(
                "sites",
                "place",
                left="requested",
                right="vacant",
                inputs={"resident": "resident"},
            ),
            *assess,
        ],
        parameters=parameters,
        seed=seed,
        max_rounds=max_rounds,
        until=Complete("stats"),
        record={
            "residents": Views("sites", "id"),
            "unhappy": View("stats", "unhappy"),
            "similarity": View("stats", "similarity"),
        },
    )
