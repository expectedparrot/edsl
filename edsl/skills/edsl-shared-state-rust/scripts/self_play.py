"""Train a tabular take-away policy with a Python or compiled EDSL environment."""

import argparse
from contextlib import nullcontext
import json
from random import Random

from edsl.sharedstate import (
    Command,
    Machine,
    StateType,
    arg,
    assign,
    choose,
    field,
    require,
    state_field,
)


def game():
    left, count = field("left"), arg("count")
    return Machine(
        name="TakeAway",
        constants={},
        fields={"left": state_field(StateType.integer(minimum=0), 10)},
        commands={
            "take": Command(
                inputs={"count": StateType.integer(minimum=1, maximum=2)},
                effects=(
                    require(count <= left, code="too_many"),
                    assign("left", left - count),
                ),
            )
        },
        view={"left": left, "limit": choose(left < 2, left, 2)},
        complete_when=left == 0,
    )


def train(engine, episodes, seed):
    rng = Random(seed)
    values = {}
    for _ in range(episodes):
        with engine.session() as session:
            view = session.render_view()
            while view["limit"]:
                actions = values.setdefault(view["left"], [0.0] * view["limit"])
                if rng.random() < 0.25:
                    index = rng.randrange(len(actions))
                else:
                    index = actions.index(max(actions))
                event = session.execute("take", {"count": index + 1})
                if event["status"] != "applied":
                    raise RuntimeError(event)
                view = session.render_view()
                # Taking the last stone wins. Otherwise the opponent moves next.
                target = (
                    1.0 if session.complete() else -max(values.get(view["left"], [0.0]))
                )
                actions[index] += 0.4 * (target - actions[index])
    return {n: row.index(max(row)) + 1 for n, row in sorted(values.items())}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", choices=["python", "rust"], default="python")
    parser.add_argument("--episodes", type=int, default=500)
    parser.add_argument("--seed", type=int, default=7)
    args = parser.parse_args()
    if args.episodes < 1:
        parser.error("--episodes must be positive")
    machine = game()
    with (
        machine.compile() if args.backend == "rust" else nullcontext(machine)
    ) as engine:
        policy = train(engine, args.episodes, args.seed)
    # Independent check. A winning move leaves a multiple of three.
    missed = [n for n in range(1, 11) if n % 3 and policy.get(n) != n % 3]
    print(json.dumps({"policy": policy, "missed_winning_positions": missed}))


if __name__ == "__main__":
    main()
