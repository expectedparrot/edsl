# The Expected Parrot approach to simulation

In this Schelling model, residents accept a neighborhood where just **40%** of their neighbors belong to their group. How do **84.47% of neighboring pairs** end up in the same group?

![The same 50 × 50 city at rounds 0 and 18. Blue circles and orange squares start mixed and form clusters. The share of occupied neighboring pairs in the same group rises from 49.65% to 84.47%.](assets/simulation/city.svg)

The first percentage is a personal minimum. Each resident counts only occupied homes next door, including diagonals. The second percentage describes the whole city after 18 rounds. We count every adjacent pair of occupied homes once. Nobody sets a target for the city.

## Why use state machines?

**Write the model once in Python and compile the whole experiment to Rust.** That’s the biggest practical payoff of the Expected Parrot (EP) approach. You can work through one person’s decision in Python, then run a city of 2,250 people without writing a second implementation.

> **86× faster on the same city.** EDSL’s Python executor took 185.81 seconds. The prebuilt Rust program took 2.17 seconds. Every resident’s location and every recorded statistic matched across all 19 boards.

Even including a fresh build, the Rust run took 6.95 seconds on our machine. The [benchmark](#11-run-the-same-plan-in-python-and-rust) compares EDSL’s two execution paths on this particular model.

How does that work? A **state machine** describes what a participant remembers, what it can observe and how it responds. Python builds those descriptions as data using operations EDSL understands. The **simulation plan** also describes who acts when, how people interact and when to stop. That gives the compiler enough information to generate the entire loop.

Consider the work inside that loop. Each of the 2,250 residents evaluates their neighborhood at setup and after each of 18 rounds. That’s **42,750 decisions** in one run. The compiled program handles all of them, matches movers to vacancies and records the results without calling back into Python between decisions.

That matters when you move from a demonstration to an experiment. Suppose you want to know whether this pattern survives a different lottery. Cross four thresholds with ten lottery seeds in a [parameter grid](#9-turn-one-run-into-an-experiment). One build covers all 40 trials. The starting board stays fixed, so you can compare each threshold under the same set of lottery seeds.

## How Schelling’s model works

Imagine a checkerboard with two kinds of pieces and a few empty squares. Scatter the pieces at random. Give each one the same rule for deciding whether to stay. Can a pattern emerge even though nobody chooses the pattern?

The [NetLogo Segregation model](https://ccl.northwestern.edu/netlogo/models/Segregation) illustrates the basic loop. Residents look around, those below their threshold seek a vacancy, and everyone checks again. Each move changes two neighborhoods. Someone who was content a moment ago may now want to leave.

There are several ways to run that loop. The NetLogo example wraps at the edges and lets residents look for nearby openings. **Our version** has fixed edges and a citywide lottery. Our 50 × 50 grid starts with 1,125 people in each group and 250 vacancies. Everyone evaluates the same board before anyone moves. If 686 people ask to leave, as they do at the start, only 250 can move that round.

## What one resident sees

Follow **A0032**, a member of group A. At the start, all three neighbors in the top left corner belong to group B. A0032 requests a move and gets one. Here are three observations from the same person’s history. Count the eight positions around the ringed resident, including diagonals.

![Three neighborhoods around A0032. At round 1, three of eight neighbors match and the resident moves. At round 2, one of eight matches and the resident gets no vacancy. At round 5, seven of eight match and the resident stays.](assets/simulation/resident.svg)

Three out of eight is 37.5%, just below the threshold. The first move didn’t solve A0032’s problem. The next move made it worse. At round 2, A0032 asked again and lost the lottery. Someone watching only the board would see a person staying put and might mistake it for satisfaction.

**The resident decides whether to request a move. The matching rule decides who gets a vacancy.** Those are separate decisions, and each leaves a different trace in the data.

## Testing, review and replication

A typical Python implementation puts the decision in a method on each person. A loop calls that method, collects requests and assigns vacancies. EDSL keeps that division of labor. A **field** stores a fact, a **command** describes an allowed change, and a **view** tells other participants what they can observe.

![A conventional loop and the corresponding EDSL definitions. Read nearby groups with Site.observe, request a move with Resident.decide, match requests to vacancies with Pair, and check the outcome with Statistics.measure.](assets/simulation/loop.svg)

The same structure that lets the compiler read the model also helps a researcher answer four questions.

- **Does the rule behave as intended?** Give a single resident two matching neighbors out of five. At exactly 40%, they should stay. You can test that boundary without building a city.
- **Who knows what?** Inspect the inputs to `Resident.decide`. The resident sees nearby groups and remembers their own threshold. The citywide segregation measure never enters that decision.
- **What changed between experiments?** Save both plans as JSON and compare them. Raising the threshold changes a parameter. Giving returning applicants priority changes the allocation rule. Making residents more tolerant after a long wait changes their memory and decision rule.
- **Can someone repeat the experiment?** The plan captures the starting addresses, rules, schedule, seeds, stopping condition and recorded outputs. A colleague with a compatible EDSL version can replay it and check the entire history, including the rounds before the city settles.

**The tradeoff is up front.** You have to name the state, declare the inputs and express each rule with operations the compiler supports. An arbitrary Python callback cannot travel with the plan. For a small, one-off calculation, that setup may cost more time than compilation saves. It pays off when you expect to run, revise or share the model repeatedly.

We’ll build the city, follow one resident and compare thresholds. Then we’ll use the same vocabulary for opinions and a market.

| If you want to understand… | Start here |
| --- | --- |
| Where the decision lives | [The resident](#1-choose-the-unit-of-behavior), [the site](#2-give-each-address-a-much-smaller-job) and [the observer](#3-define-the-outcome-before-running-the-simulation) |
| How a round works | [The starting map](#4-build-a-population-and-a-map), [the connections](#5-connect-observations-decisions-and-requests) and [the schedule](#6-specify-the-initial-conditions-clock-and-stopping-rule) |
| How to inspect and analyze a run | [The JSON plan](#7-freeze-the-experiment-and-inspect-it), [A0032’s history](#8-run-the-plan-and-reconstruct-one-persons-history) and [parameter grids](#9-turn-one-run-into-an-experiment) |
| How to apply it elsewhere | [Opinions and markets](#10-reuse-the-design-outside-a-city) and [the Rust backend](#11-run-the-same-plan-in-python-and-rust) |

## How to read and run this guide

The Python blocks form one program. Run them in order in this EDSL checkout with its virtual environment active. This guide selects Rust for the full board. The first build requires Cargo and a Rust toolchain. The library defaults to Python when you omit the backend. Set `backend = "python"` to run the model entirely in Python. The small checks run quickly in Python. The full board and grid take longer.

If you just want to run the finished model, the [example module](../edsl/examples/shared_state/schelling.py) provides `schelling().run(backend="rust")`. Below we build that same plan explicitly.

```python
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
    field,
    reduce,
    state_field,
)

side, vacancies = 50, 250
seed, threshold, max_rounds = 42, 0.40, 100
backend = "rust"
```

## 1. Choose the unit of behavior

An EDSL `Agent` can supply a persona with a name and traits. In this example we use an `AgentList` as a roster. Each row supplies the starting facts about one person. A separate `Resident` machine carries that person's behavior and memory through time. No survey, prompt, LLM call or subclass of `Agent` is involved.

| Object | Instances | What stays with it | What it does |
| --- | ---: | --- | --- |
| Resident | 2,250 | Identity, group, threshold | Examines neighbors and requests a move |
| Site | 2,500 | Address and list of adjacent addresses | Reports local groups, relays a request and exchanges occupants |
| Statistics | 1 | Citywide counts from the latest assessment | Reports similarity and whether anyone still wants to move |
| Schedule | One per plan | Order of operations and matching rule | Coordinates observations, decisions, moves and measurements |

Start with the resident. If we can test the preference with a list of five neighbors and no city, we have a useful boundary around the decision.

```python
def _resident():
    """A person keeps the same machine, preferences and group across moves."""
    nearby = arg("neighbors")
    occupied = nearby.length() - reduce("count_equal", nearby, value="")
    same = reduce("count_equal", nearby, value=field("group"))
    # Strict inequality means a tie or an empty neighborhood is acceptable.
    wants = same < occupied * field("threshold")
    return Machine(
        name="Resident",
        constants={},
        fields={
            "id": state_field(T.text(), ""),
            "group": state_field(T.choice(["A", "B"]), "A"),
            "threshold": state_field(T.number(minimum=0, maximum=1), 0.4),
            "move": state_field(T.boolean(), False),
            "same": state_field(T.integer(), 0),
            "occupied": state_field(T.integer(), 0),
        },
        commands={
            "initialize": Command(
                {
                    "id": T.text(),
                    "group": T.choice(["A", "B"]),
                    "threshold": T.number(minimum=0, maximum=1),
                },
                tuple(assign(k, arg(k)) for k in ("id", "group", "threshold")),
            ),
            "decide": Command(
                {"neighbors": T.sequence(T.text())},
                (
                    assign("move", wants),
                    assign("same", same),
                    assign("occupied", occupied),
                ),
            ),
        },
        view={
            "id": field("id"),
            "move": field("move"),
            "unhappy": choose(field("move"), 1, 0),
            "same": field("same"),
            "occupied": field("occupied"),
        },
    )
```

Read `decide` from the inside out.

- `arg("neighbors")` is the only observation supplied to this command. Each element is `"A"`, `"B"` or `""` for a vacancy.
- `field("group")` and `field("threshold")` read the resident’s own state. Initialization sets these once. Everyone starts with the same threshold in this experiment.
- `same < occupied * field("threshold")` expresses the decision without division. A tie is acceptable. When all neighboring sites are vacant, the comparison is `0 < 0`, so the person stays.
- `assign` describes a change to a field. The expressions for a command read its starting state. We use the local expressions `same` and `occupied` in the comparison so it uses the observation just received.
- `view` is the public interface. The matcher can learn that someone wants to move. The threshold stays inside the resident. `unhappy` encodes the same decision as zero or one for aggregation.

Python builds a description here. For instance, `<` on these EDSL expressions constructs a comparison to evaluate later. A Python `if` would try to choose a branch while building the machine. Use `choose(condition, yes, no)` when the choice depends on a value at simulation time.

### Test a decision in isolation

```python
observed = ["A", "A", "B", "B", "B", ""]  # Two of five occupied neighbors.
for name, minimum in [("Ada", 0.40), ("Bo", 0.50)]:
    person = _resident().session()
    person.execute("initialize", {"id": name, "group": "A", "threshold": minimum})
    person.execute("decide", {"neighbors": observed})
    print(name, person.render_view()["move"])  # Ada False, Bo True
    person.execute("decide", {"neighbors": ["", ""]})
    assert person.render_view()["move"] is False
```

These two people see the same street. Only their preferences differ. This is a unit test of the decision rule. We’ll return to one common threshold for the city.

## 2. Give each address a much smaller job

The site knows who lives there and which groups are next door. It has no threshold. Its `relay` command stores the occupant’s answer. A vacant address has no occupant and therefore no answer.

```python
def _site():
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
            "occupant": choose(vacant, None, resident.get("id")),
            "group": resident.get("group"),
            "vacant": vacant,
            "neighbors": field("neighbors"),
            # EDSL equality maps a null or false request to false.
            "requested": field("request") == True,  # noqa: E712
        },
    )
```

Two representations of vacancy serve different purposes. The board uses an empty string for an empty cell, which makes the grid easy to export. The `occupant` view exposes a null key for an empty address, so the many vacancies are all skipped when matching residents to addresses.

The `resident` record exchanged by `place` is a label containing the ID and group. That’s enough for a neighbor to observe the group and for the plan to find the person. The resident machine remains alive at its original population index. If we add a memory of past moves, that memory belongs there. A site clears its old request whenever its occupant changes.

## 3. Define the outcome before running the simulation

The individual rule asks, “Is my neighborhood acceptable?” Our aggregate question is, “Of all adjacent pairs of occupied addresses, what fraction are in the same group?” Those are different quantities. The statistics machine computes both the count of outstanding requests and the pair share.

```python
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
```

Each resident contributes one count per occupied neighbor. Every occupied pair appears twice, once in each direction, so the factor of two cancels in `sum(same) / sum(occupied)`. A person with eight neighbors contributes more to this ratio than someone with two. Averaging people’s individual fractions would weight people equally and answer a different question. With no occupied pairs, the ratio is undefined and the view returns `None`.

The completion predicate is `unhappy == 0`. We never tell residents to raise the citywide similarity measure. Whatever similarity emerges is an outcome of local decisions and the move rule.

## 4. Build a population and a map

```python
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
```

The board is a flat list in row order. Cell `i` has zero-based coordinates `divmod(i, side)`. A corner has three neighbors, an interior site has eight and the edges do not wrap. The shuffled addresses give 1,125 residents to each group and leave 250 vacancies.

`people` and `sites` are two different orderings. A position in `people` always refers to the same person. A position in `sites` always refers to the same address. The roster’s `cell` is the **starting** address only. Reading it again after a move would give a resident the wrong neighborhood.

## 5. Connect observations, decisions and requests

The plan describes who can read what. It uses the same four steps after initial placement and after each round of moves.

```python
observe = Each(
    "sites", "observe", {"neighbors": Gather("sites", "group", "neighbors")}
)
decide = Each(
    "residents",
    "decide",
    {"neighbors": Lookup("sites", "neighbors", by="occupant", match="id")},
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
```

| Step | How the input is constructed | What changes |
| --- | --- | --- |
| `observe` | `Gather` reads the group at each adjacent address listed in this site’s fixed member record. | Each site gets a fresh list of neighboring groups. |
| `decide` | `Lookup` finds the site whose current `occupant` equals this resident’s `id`. | The resident reads that site’s observations and sets its own `move` flag. |
| `relay` | A reverse `Lookup` finds the resident whose `id` equals this site’s `occupant`. | The address receives the request, or null for a vacancy. |
| `measure` | `Views` collects the individual counts in resident order. | The singleton statistics machine updates its totals. |

Think of `Lookup` as a join on public identifiers. It runs inside a simultaneous `Each` and uses text keys. In `Lookup("sites", "neighbors", by="occupant", match="id")`, the first two arguments specify which column to return. `by` names the key on the population being searched. `match` names the key on the member making the read. A non-null key must match exactly one row. The executor builds an index for this step, so each person can find their address without scanning the whole city. It rebuilds the index after moves.

`Each` runs a command for every member. Its default mode is simultaneous. All members read the same snapshot and the step commits their updates together. The next step sees those updates. `Call` addresses one machine. Here the difference between a person seeing a neighborhood and a statistician seeing the population is explicit in the wiring.

## 6. Specify the initial conditions, clock and stopping rule

```python
plan = Simulation(
    machines={
        "residents": Population(_resident(), members=people),
        "sites": Population(_site(), members=sites),
        "stats": _statistics(),
    },
    setup=[
        Each(
            "residents",
            "initialize",
            {
                "id": Member("id"),
                "group": Member("group"),
                "threshold": Param("threshold"),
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
    parameters={"threshold": threshold},
    seed=seed,
    max_rounds=max_rounds,
    until=Complete("stats"),
    record={
        "residents": Views("sites", "id"),
        "unhappy": View("stats", "unhappy"),
        "similarity": View("stats", "similarity"),
    },
)
```

`Population` creates independent copies of a machine from one definition. In `setup`, `Member` reads each copy’s input record and `Param` supplies the shared experimental value. After initialization and placement, `*assess` expands the four steps above. The resulting observation is **round zero**. If everyone is already satisfied, the run stops there.

Each subsequent round starts with the requests outstanding on the previous board.

1. `Pair` shuffles the site indices using the run seed and schedule position. It forms two disjoint lists, addresses with requests and vacancies, then pairs them without replacement.
2. The map `{"resident": "resident"}` sends the partner’s public `resident` value to the local `place` command. Both sides read before either side writes. The destination receives a person’s label and the origin receives the vacancy.
3. Unmatched residents stay. An address vacated this round becomes available next round. A mover accepts the assigned vacancy without inspecting its neighbors first.
4. Everyone reassesses, including people who stayed. The statistics machine counts the new requests. The plan checks `Complete("stats")` and the round limit, then records the selected outputs.

This version models a **request to leave** and a **lottery for vacant addresses**. Destination choice is a separate modeling assumption. To model residents who inspect offers, introduce an offer step, let the resident evaluate it, and commit accepted moves only. That change can produce a different path even at the same threshold.

## 7. Freeze the experiment and inspect it

```python
import json

plan_json = plan.to_json()
spec = json.loads(plan_json)
print(json.dumps(spec["schedule"][2], indent=2))  # Who makes the decision?
decision = spec["machines"]["residents"]["machine"]["commands"]["decide"]
print(decision["effects"][0]["args"][0]["op"])     # less_than
restored = Simulation.from_json(plan_json)
assert restored.to_dict() == spec

# Review a proposed change without rerunning the experiment.
from dataclasses import replace

alternative = replace(plan, parameters={"threshold": 0.50}).to_dict()
changed = [k for k in spec if spec[k] != alternative[k]]
assert changed == ["parameters"]
print(spec["parameters"], alternative["parameters"])
```

Here is the serialized decision step.

```json
{
  "op": "each",
  "target": "residents",
  "command": "decide",
  "inputs": {
    "neighbors": {
      "op": "lookup",
      "args": ["sites", "neighbors", "occupant", "id"]
    }
  },
  "mode": "simultaneous"
}
```

The schedule names the decision maker. The resident definition contains the actual comparison. Changing the threshold from 0.40 to 0.50 changes a number in `parameters`. Changing the treatment of ties changes an operator inside `decide`. Changing who sees which information changes a binding in the schedule. These are three distinct, reviewable changes.

**Serialization works because the rules themselves are data.** Python loops, functions and the initial shuffle help construct the plan. The saved plan contains the resulting roster, typed fields, expression trees, commands, schedule and experimental design. It carries no arbitrary Python callback to execute on the next machine. A compatible interpreter or compiler supplies the meaning of each operation. New operations need runtime support, and saving JSON alone doesn’t make arbitrary Python portable.

For a reproducible comparison, keep the serialized plan, the EDSL revision and the result tables together. If you override parameters or repetitions at run time, save the effective design as well. Keep private inputs out of plans you distribute. Public views limit what other machines can read during execution. The plan file itself includes the starting data.

## 8. Run the plan and reconstruct one person’s history

```python
results = restored.run(backend=backend)
rows = results.rows["rounds"]
final = results.rows["runs"][0]
print(final["stop_reason"], final["round"], final["unhappy"], final["similarity"])

# Reconstruct A0032's experience independently from the saved boards.
groups = {p["id"]: p["group"] for p in people}
who = "A0032"
for row in rows[:6]:
    board = row["residents"]
    cell = board.index(who)
    nearby = [groups[board[j]] for j in neighbors(cell, side) if board[j]]
    same = nearby.count(groups[who])
    print(row["round"], cell, same, len(nearby), same < threshold * len(nearby))
```

| Round | A0032’s address | Same group / occupied | Requests a move | What happens next |
| ---: | ---: | ---: | --- | --- |
| 0 | 0 | 0 / 3 | Yes | Moves to 284 |
| 1 | 284 | 3 / 8 | Yes | Moves to 1417 |
| 2 | 1417 | 1 / 8 | Yes | Stays at 1417 |
| 3 | 1417 | 0 / 7 | Yes | Moves to 1584 |
| 4 | 1584 | 1 / 8 | Yes | Moves to 1557 |
| 5 | 1557 | 7 / 8 | No | Stays through round 18 |

Rounds 2 and 3 show why the distinction matters. A0032 requests a move but gets no vacancy that round. While they stay in place, their neighborhood changes. An analysis that infers preferences solely from observed moves would miss this request.

### Check the accounting

```python
from collections import Counter

initial = Counter(row_id for row_id in rows[0]["residents"] if row_id)
assert initial == Counter(groups.keys())
moves = [0]
for before, after in zip(rows, rows[1:]):
    old, new = before["residents"], after["residents"]
    assert Counter(p for p in new if p) == initial      # No lost or copied people.
    assert new.count("") == vacancies
    arrivals = [i for i, p in enumerate(new) if p and p != old[i]]
    assert all(old[i] == "" for i in arrivals)          # Only prior vacancies.
    assert len(arrivals) == min(vacancies, before["unhappy"])
    moves.append(len(arrivals))
print(len(rows), sum(moves), final["rejections"])       # 19, 1615, 0
```

| Round | Moves into this round | Requests after assessment | Same-group share of occupied pairs |
| ---: | ---: | ---: | ---: |
| 0 | 0 | 686 | 49.65% |
| 1 | 250 | 545 | 54.21% |
| 5 | 214 | 130 | 76.35% |
| 10 | 26 | 20 | 83.32% |
| 18 | 1 | 0 | 84.47% |

The first round has 686 requests and 250 vacancies. After 250 moves, 545 residents want to move. Subtracting 250 from 686 would miss both dissatisfied arrivals and people whose neighbors changed.

At round 18, every resident accepts their current neighborhood. A **40% individual minimum** coexists with **84.47% same-group pairs**. Nobody asked for 84.47%. This is a result for these rules, this initial placement and this lottery. It doesn't establish that all starting positions converge or that individual preferences can be estimated directly from a city's aggregate segregation.

The movie is a rendering of these 19 saved boards. From the repository root, `python -m scripts.schelling_demo my-run` generates the default experiment and movie in a new directory. The renderer needs Pillow and FFmpeg with libx264. Rendering has no role in deciding a move.

## 9. Turn one run into an experiment

Start by varying the threshold with the board held fixed. We only need the two aggregate measurements at the end of each trial.

```python
compact = replace(
    plan,
    history=False,
    record={k: plan.record[k] for k in ("unhappy", "similarity")},
)
grid = compact.grid(threshold=[0.25, 0.33, 0.40, 0.50])
trials = grid.run(backend=backend)
for r in trials.rows["runs"]:
    print(r["param.threshold"], r["round"], r["stop_reason"], r["similarity"])
```

| Minimum share | Rounds | Final same-group pair share | Stop reason |
| ---: | ---: | ---: | --- |
| 25% | 9 | 56.07% | `until` |
| 33% | 10 | 73.66% | `until` |
| 40% | 18 | 84.47% | `until` |
| 50% | 24 | 88.08% | `until` |

The single-seed comparison suggests a question for a larger experiment. How much does the difference between 33% and 40% vary across lotteries and starting boards?

- **Vary the lottery.** `replace(grid, repetitions=10)` describes 40 runs. Every threshold uses seeds 42 through 51. Compare thresholds within each replicate, then summarize the paired differences. The same shuffle can produce different matches because the set of applicants changes.
- **Vary the initial board.** Build a new roster for each layout seed. With the example module, pass `schelling(roster=personas(seed=layout_seed), seed=42)` to hold the lottery seed fixed. Record the layout seed alongside the outputs. Changing the seed on an already saved plan leaves its initial addresses intact.
- **Check termination.** `until` means the specified condition held. `max_rounds` means the time limit was reached first. Report how often that happens. A final measurement at the limit can still describe a changing system.

### Choose the right observation

| Question | EDSL dataset | Unit of observation |
| --- | --- | --- |
| How did each trial end? | `trials.runs` | One final row per parameter combination and replicate |
| When did people stop requesting moves? | `results.rounds` | One row per recorded round, including setup |
| Who occupied a particular site? | `results.members("residents")` | One row per round and site, vacancies included |
| Which command received which inputs? | `results.events` | One command invocation when `trace=True` |

The column named `residents` comes from `Views("sites", "id")`. Its `member_index` identifies a **site**. Use the ID in that column to follow a **person**. To analyze requests directly, add `Views("residents", "id")` and `Views("residents", "move")` to `record` under distinct names and expand those two aligned arrays together.

```python
# Raw records work with the standard library. EDSL Datasets also support pandas.
summary = trials.runs.to_dicts(remove_prefix=False)
assert len(summary) == grid.run_count == 4
assert not trials.rows["rounds"]  # history=False

# Inspect two rounds on a small board before turning on a large trace.
from edsl.examples.shared_state.schelling import schelling

small = schelling(side=5, vacancies=3, max_rounds=2)
debug = small.run(trace=True)
event = next(e for e in debug.rows["events"] if e["command"] == "decide")
print(event["machine"], event["index"], event["inputs"], event["status"])
```

A trace records the command, inputs and execution status. An accepted `decide` command can yield either choice. Inspect the `move` view to see the choice itself. All selected rows are held in memory, so reserve full traces for small experiments. Use `trials.runs.to_pandas()` for a DataFrame if pandas is installed.

### Learn a resident’s rule from data

Remember A0032 losing the lottery? A researcher might observe the address change but miss the request. We can use this simulation to find out how much the distinction matters.

We trained two small neural networks on the same 1,080 synthetic observations. Each saw how many neighbors belonged to the resident’s group and how many homes were occupied next door. One network predicted requests. The other predicted completed moves. Only 120 of the 318 requests in the training data became moves.

The saved networks contain their coefficients and activation functions. Here we place the first one inside the resident. A score above 0.5 triggers a request. The city still runs the same lottery.

```python
from pathlib import Path
from edsl.sharedstate import NeuralNetwork

folder = Path("examples/neural_policies")  # Run from the repository root.
learned = NeuralNetwork.from_json((folder / "requested.policy.json").read_text())
print(learned.forward(same=3, occupied=8))  # A0032 gets a score of about 0.995.

learned_plan = schelling(policy=learned, cutoff=0.5, seed=42)
learned_result = learned_plan.run(backend=backend)
assert [r["residents"] for r in learned_result.rows["rounds"]] == [
    r["residents"] for r in rows
]
```

| Training label | Score cutoff | Initial requests | Final same-group pair share, seed 42 |
| --- | ---: | ---: | ---: |
| Requests | 0.50 | 686 | 84.47% |
| Completed moves | 0.50 | 0 | 49.65% |
| Completed moves | 0.25 | 657 | 78.16% |

The request model reproduced the original decision for all 45 possible combinations of neighbor counts. The move model’s highest score was about 0.4545. At a cutoff of 0.5, nobody asked and the simulation stopped at setup. The move model had learned something about the scarcity of vacancies as well as the residents’ preferences. Feeding that score into a second lottery can count scarcity twice.

[Explore the paired runs](../examples/neural_policies/report.html) or [inspect the training code](../examples/neural_policies/study.py). The [policy guide](../examples/neural_policies/README.md) also shows how to import a fitted scikit-learn or PyTorch network and how to build a worker who evaluates wage offers. These examples use frozen weights. Training happens outside the simulation.

## 10. Reuse the design outside a city

### Opinions make timing visible

Four people begin at 0, 0.25, 0.75 and 1. At each update, a person moves halfway toward the mean of the four current opinions, including their own. The person’s rule is identical in both runs below. Only the update order changes.

```python
from edsl.examples.shared_state.simulation_plans import opinions, market

for mode in ("simultaneous", "sequential"):
    one = opinions(mode).run(max_rounds=1).rows["runs"][0]
    print(mode, one["opinions"], one["mean"])
```

With simultaneous reads, the first two people move to 0.25 and 0.375 and the mean stays at 0.5. With sequential reads, the second person sees that the first has already moved. The mean they see is 0.5625, so they move to 0.40625. The final mean after one pass is about 0.53088. **Timing is a substantive assumption.**

`Each(mode="random")` also makes changes visible immediately, in a seeded random order. `Parallel` lets distinct targets read a common snapshot. It defines which values participants can see, with no guarantee of multiple CPU threads. `When` and `Repeat` express conditional and bounded repeated steps.

### A market gives us an analytical test

In the [market example](../edsl/examples/shared_state/simulation_plans.py), a firm chooses labor demand at a quoted wage and reports profits. A household owns the firm, receives those profits and chooses labor supply and consumption. An auctioneer uses excess labor demand to update the wage bracket. It checks that both labor and goods markets clear. The auctioneer never chooses the household’s hours.

The good has price one. With productivity `A`, the firm maximizes `A√L − wL`. Its first-order condition gives `w = A/(2√L)`. The household maximizes `(wL + profit)(T − L)` with time endowment `T`, taking profit as given. Its interior condition is `w(T − L) = wL + profit`. At market clearing, income equals output `A√L = 2wL`. Hence `T − L = 2L`, so `L = T/3`. We can test the simulation against that prediction.

```python
from math import isclose, sqrt

design = market().grid(productivity=[0.5, 1.0, 2.0], endowment=[1.0, 2.0, 3.0])
outcomes = design.run(history=False).rows["runs"]
assert len(outcomes) == 9  # Cartesian product of the two axes.
for row in outcomes:
    A, T_endowment = row["param.productivity"], row["param.endowment"]
    assert row["stop_reason"] == "until"
    assert isclose(row["hours"], T_endowment / 3, abs_tol=2e-7)
    assert isclose(row["wage"], A * sqrt(3 / (4 * T_endowment)), abs_tol=2e-7)
```

The city has a conservation check. The opinion model has a mean-preservation check under simultaneous updates. The market has a closed-form solution. Each gives an independent reason to trust the implementation beyond the fact that a run finished.

## 11. Run the same plan in Python and Rust

The Python executor is useful for short runs and inspecting behavior. The Rust compiler emits a Cargo project with the machine definitions in `src/machines.rs` and the schedule in `src/plan.rs`. The native executable runs the entire design, including the grid and stopping checks, in one process. It writes the three result tables as JSON when finished.

```python
if backend == "rust":
    # Check every recorded board and statistic, including setup.
    reference = small.run(backend="python")
    compiled = small.compile()
    compiled.build()
    assert compiled.run().rows == reference.rows
```

For the 50 × 50 model above, both backends reproduced every resident ID and statistic across the 19 recorded boards. These wall times are from one Apple Silicon Mac running Python 3.12.7, with the plan already loaded and movie rendering excluded.

| Execution path | Seconds | Speed relative to Python |
| --- | ---: | ---: |
| Python, one run | 185.81 | 1× |
| Rust, fresh EDSL build and run, one run | 6.95 | 27× |
| Rust, cached `plan.run`, median of three | 2.20 | 85× |
| Rust, prebuilt `compiled.run`, median of three | 2.17 | 86× |

The Rust times include process startup and returning the JSON results to Python. Cargo dependencies were available locally. These numbers apply to the version with separate resident and site machines. For a small model the build cost can dominate.

Compilation fixes the design, so change the plan and rebuild to change a rule. A cached build can be reused. Check that the compiler supports the operations in your machines. Floating-point reductions can differ between runtimes, especially near a stopping threshold. Compare full trajectories on representative cases before scaling up.

### Reproduce the default experiment from the command line

With this checkout’s `ep` active, run these in a fresh directory. The first command builds the equivalent example plan. The next checks the saved plan.

```bash
ep state plan --example schelling -o city.json
ep state plan city.json
ep state run-plan city.json --backend rust -o results.json
ep state compile city.json --target native -o city-run
./city-run > native-results.json
```

Check the exit code, JSON `status` and `warnings` of each `ep` command. The standalone binary writes raw tables. Check its exit code before reading that file. A compiled simulation runs to completion. The HTTP server target for individual shared-state machines serves a different use case where an external client supplies commands over time.

## A checklist for a new simulation

1. **Who decides?** Give each actor the state it needs to choose. Test one decision with a hand-built observation.
2. **Who knows what?** Declare the views and wire the smallest useful observation into each command.
3. **Who coordinates?** Separate requests from allocation, matching, clearing or other institutional rules.
4. **What happens together?** Write down the initial observation, update order and moment at which each measurement is taken.
5. **What ends a run?** Specify the substantive stopping condition and a finite bound. Keep the reason in the analysis.
6. **What would expose a mistake?** Check a boundary case, conserved quantity or analytical prediction, then compare execution backends.
7. **What varies across trials?** Distinguish parameter values, initial conditions and random draws. Save the plan and output columns needed to answer the question.

In the city, the key test is still the smallest one. Give a single resident five occupied neighbors, two in their own group. At 40% they stay. At 50% they ask to leave. Everything else in the experiment explains how thousands of such choices interact.

Further reading includes the [simulation plan reference](en/latest/shared-state/simulation-plans.mdx), [shared-state overview](shared_state.md) and [executable simulation tests](../tests/sharedstate/test_simulation_plans.py).
