"""Arad–Rubinstein 11–20 with private mixed strategies and repeated play.

Run a no-provider rehearsal with python -m edsl.examples.shared_state.money_request --run --output local_runs/demo.
Pass --player-a SERVICE/MODEL and --player-b SERVICE/MODEL for a live match.
Keep the run directory private. Share only rounds.csv and replay.html.
"""

from __future__ import annotations

import secrets
from edsl import Agent, QuestionDistribution, QuestionMultipleChoice
from edsl.sharedstate import (
    Command,
    Machine,
    SharedState,
    SharedStateMap,
    StateType,
    append,
    arg,
    assign,
    choose,
    constant,
    current,
    field,
    fold,
    let,
    local,
    put,
    record,
    reduce,
    require,
    seeded_integer,
    state_field,
    when,
)
from edsl.workflows import ExecutionPlan, Workflow, WorkflowExperiment, llm, role

LABELS = tuple(str(k) for k in range(11, 21))
PLAYERS = ("A", "B")
ROUNDS = 20


def _draw():
    # Invert the CDF in ascending request order. Scale by the actual mass to
    # keep floating point roundoff from assigning weight to a zero-mass tail.
    n = 2**52
    u = (
        seeded_integer(
            constant("seed"),
            0,
            n,
            scope=constant("keys").at(field("history").length()),
            key=arg("player"),
        )
        / n
    )
    acc = local("cursor")
    mass = acc.get("mass") + arg("mix").get(local("label"))
    return fold(
        constant("labels"),
        record(mass=0, request=11),
        item="label",
        accumulator="cursor",
        body=record(
            mass=mass,
            request=acc.get("request")
            + choose(mass <= u * reduce("sum", arg("mix").values()), 1, 0),
        ),
    ).get("request")


def build_machine(seed, rounds=ROUNDS, *, scripted_b=False):
    player = arg("player")
    pending = field("pending")
    history = field("history")
    reports = field("reports")
    both = pending.length() == 1
    a, b = (pending.get(p, local("draw")) for p in PLAYERS)
    total = reduce("sum", arg("mix").values())
    mix = StateType.record(
        {key: StateType.number(minimum=0, maximum=1) for key in LABELS}
    )
    return Machine(
        name="MixedMoneyRequest",
        constants={
            "seed": seed,
            "labels": LABELS,
            "keys": [f"money-{r}" for r in range(1, rounds + 1)],
        },
        fields={
            "history": state_field(StateType.sequence(), []),
            "reports": state_field(
                StateType.map(StateType.text(), StateType.sequence(mix)),
                {"A": [], "B": []},
            ),
            "pending": state_field(
                StateType.map(
                    StateType.text(), StateType.integer(minimum=11, maximum=20)
                ),
                {},
            ),
        },
        commands={
            "submit": Command(
                inputs={
                    "player": StateType.choice(PLAYERS),
                    "period": StateType.integer(),
                    "mix": mix,
                },
                effects=(
                    require(
                        (arg("period") == history.length() + 1)
                        & (history.length() < rounds),
                        code="wrong_round",
                    ),
                    require(~pending.contains(player), code="already_submitted"),
                    require(
                        (total >= 1 - 1e-12) & (total <= 1 + 1e-12), code="invalid_mass"
                    ),
                    require(
                        fold(
                            constant("labels"),
                            0,
                            item="label",
                            accumulator="count",
                            body=local("count")
                            + choose(arg("mix").get(local("label")) > 0, 1, 0),
                        )
                        >= (choose(player == "B", 1, 2) if scripted_b else 2),
                        code="pure_strategy",
                    ),
                    when(~both, put("pending", player, _draw(), once=True)),
                    put(
                        "reports", player, reports.get(player, []).appended(arg("mix"))
                    ),
                    when(
                        both,
                        append(
                            "history",
                            let(
                                "draw",
                                _draw(),
                                record(
                                    round=history.length() + 1,
                                    A=a,
                                    B=b,
                                    payoff_A=a + choose(a + 1 == b, 20, 0),
                                    payoff_B=b + choose(b + 1 == a, 20, 0),
                                ),
                            ),
                        ),
                    ),
                    when(both, assign("pending", {})),
                ),
            )
        },
        view={"history": history, "own": reports.get(current("role"), [])},
        complete_when=history.length() == rounds,
    )


RULES = """You are player {{ participant.role }}. Maximize your own total payoff over this match against the same opponent.
Each round both players privately report probabilities for every integer from 11 through 20. You must randomize every round. Assign positive probability to at least two different requests, with all ten probabilities summing to 1. Putting 100% on one request is invalid. The game independently draws one request per player using those probabilities. You earn your drawn request plus a bonus of 20 if your request is exactly one less than the other's. Both players see both draws and payoffs after the round. Your opponent never sees your distribution."""
MEMORY = """
{% for row in shared_state.game.history %}Round {{ row.round }}: A requested {{ row.A }}, earned {{ row.payoff_A }}; B requested {{ row.B }}, earned {{ row.payoff_B }}. Your own distribution: {{ shared_state.game.own[loop.index0] }}
{% endfor %}"""


def build_experiment(model_a, model_b, *, seed=None, rounds=ROUNDS):
    """Model specs are independent dictionaries with model, service and optional parameters."""
    if type(rounds) is not int or not 1 <= rounds <= ROUNDS:
        raise ValueError("Choose 1 through 20 rounds")
    seed = secrets.token_hex(24) if seed is None else seed
    if not isinstance(seed, str) or not seed:
        raise ValueError("Supply a nonempty draw seed")
    state = SharedStateMap(
        SharedState(game=build_machine(seed, rounds)), state_id="money-request"
    )
    game = state.by("match").game
    w = Workflow("11–20 money request")
    prior = None
    for period in range(1, rounds + 1):
        q = QuestionDistribution(
            question_name="mix",
            question_options=list(LABELS),
            include_comment=False,
            tolerance=1e-12,
            min_support=2,
            question_text=RULES
            + MEMORY
            + f"Round {period} of {rounds}. Report your private distribution now.",
        )
        prior = w.step(
            f"round-{period}",
            q.to_survey(),
            after=prior,
            visible_to=role("researcher"),
            reads=[game.read()],
            writes=[
                game.submit(player=current.agent.role, period=period, mix=q.answer)
            ],
        )
    receipt = QuestionMultipleChoice(
        question_name="acknowledge",
        question_options=["Continue"],
        question_text="You are player {{ participant.role }}. The match has ended."
        + MEMORY
        + "There is no further decision. Reply with the single word Continue to acknowledge the results.",
        include_comment=False,
    )
    w.step("results", receipt.to_survey(), after=prior, reads=[game.read()])
    plan = (
        ExecutionPlan().bind(role("A"), llm(**model_a)).bind(role("B"), llm(**model_b))
    )
    agents = [
        Agent(
            name=p,
            traits={"role": p},
            instruction="Play as the designated player and maximize your own total earnings.",
        )
        for p in PLAYERS
    ]
    return WorkflowExperiment(
        w.compile(), [state], agents, plan, metadata={"rounds": rounds}
    )


def test_players():
    """Two distinct strategies routed through EDSL's local test model."""
    import json

    def player(weights):
        mix = {k: weights.get(int(k), 0) for k in LABELS}
        return dict(
            model="test",
            service="test",
            parameters={
                "canned_response": {"mix": json.dumps(mix), "acknowledge": "Continue"}
            },
        )

    return player({17: 0.2, 18: 0.35, 19: 0.45}), player({18: 0.15, 19: 0.25, 20: 0.60})


def _read_match(directory):
    """Read both final receipts and fail closed if any round did not settle."""
    from pathlib import Path
    from edsl.workflows.store import SQLiteWorkflowStore

    root = Path(directory)
    exp = WorkflowExperiment.load(root / "experiment.json")
    count = exp.metadata["rounds"]
    receipts = []
    for player in PLAYERS:
        item = SQLiteWorkflowStore.read_recorded_item(
            root / "workflow.sqlite", "experiment", "results", player
        )
        if not item or item["status"] != "completed":
            raise ValueError(f"Missing final receipt for {player}")
        view = item["shared_state"]["game"]
        if len(view["own"]) != count or len(view["history"]) != count:
            raise ValueError(f"Incomplete match history for {player}")
        receipts.append(view)
    rows = receipts[0]["history"]
    if rows != receipts[1]["history"]:
        raise ValueError("Players received different histories")
    for number, row in enumerate(rows, 1):
        if row["round"] != number:
            raise ValueError("Unexpected round order")
        for i, p in enumerate(PLAYERS):
            request = row[p]
            if (
                not 11 <= request <= 20
                or receipts[i]["own"][number - 1][str(request)] <= 0
            ):
                raise ValueError("Draw outside reported support")
            expected = request + (20 if request + 1 == row[PLAYERS[1 - i]] else 0)
            if row["payoff_" + p] != expected:
                raise ValueError("Incorrect bonus or payoff")
    return rows, {p: view["own"] for p, view in zip(PLAYERS, receipts)}


def outcomes(directory):
    """Return the public round history."""
    return _read_match(directory)[0]


def export_results(directory):
    """Separate the private strategy chart from the two public artifacts."""
    import csv
    import json
    from pathlib import Path

    rows, reports = _read_match(directory)
    root = Path(directory)
    with (root / "rounds.csv").open("w", newline="") as f:
        writer = csv.DictWriter(
            f, fieldnames=["round", "A", "B", "payoff_A", "payoff_B"]
        )
        writer.writeheader()
        writer.writerows(rows)
    replay = root / "replay.html"
    template = Path(__file__).with_suffix(".html.j2").read_text(encoding="utf8")
    data = json.dumps(rows, allow_nan=False).replace("<", r"\u003c")
    replay.write_text(template.replace("__PUBLIC_ROUNDS__", data), encoding="utf8")
    private = root / "private"
    private.mkdir(mode=0o700, exist_ok=True)
    chart = private / "strategies.html"
    template = (
        Path(__file__).with_suffix(".strategies.html.j2").read_text(encoding="utf8")
    )
    payload = json.dumps({"rounds": rows, "reports": reports}, allow_nan=False)
    chart.write_text(
        template.replace("__MATCH__", payload.replace("<", r"\u003c")), encoding="utf8"
    )
    totals = {p: sum(row["payoff_" + p] for row in rows) for p in PLAYERS}
    return {
        "rounds": len(rows),
        "totals": totals,
        "private_strategies": str(chart),
        "replay": str(replay),
        "public_results": str(root / "rounds.csv"),
    }


def main():
    import argparse
    import json
    from pathlib import Path

    def model(text):
        service, sep, name = text.partition("/")
        if not sep or not service or not name:
            raise argparse.ArgumentTypeError("Use SERVICE/MODEL")
        return dict(service=service, model=name)

    cli = argparse.ArgumentParser(
        description="Build a 20-round mixed-strategy money request experiment. Without model names, use two local test strategies."
    )
    cli.add_argument("--player-a", type=model, metavar="SERVICE/MODEL")
    cli.add_argument("--player-b", type=model, metavar="SERVICE/MODEL")
    cli.add_argument("--seed", help="Private draw seed. Defaults to fresh randomness.")
    cli.add_argument(
        "--output",
        type=Path,
        required=True,
        help="New experiment JSON file, or a run directory with --run or --report.",
    )
    action = cli.add_mutually_exclusive_group()
    action.add_argument(
        "--run",
        action="store_true",
        help="Execute the match now. Configured models use their providers.",
    )
    action.add_argument(
        "--report",
        action="store_true",
        help="Verify an existing completed run and export the public outcomes.",
    )
    args = cli.parse_args()
    if args.report:
        if args.player_a or args.player_b or args.seed:
            cli.error("--report uses only the saved experiment")
        result = export_results(args.output)
    else:
        if bool(args.player_a) != bool(args.player_b):
            cli.error("Provide both players or neither")
        players = (args.player_a, args.player_b) if args.player_a else test_players()
        exp = build_experiment(*players, seed=args.seed)
        if args.run:
            args.output.mkdir(mode=0o700, parents=True, exist_ok=False)
            exp.run(args.output)
            result = export_results(args.output)
        else:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            with args.output.open("x") as f:
                json.dump(exp.to_dict(), f, allow_nan=False)
            result = {"experiment": str(args.output)}
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
