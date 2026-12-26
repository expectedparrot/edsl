"""Write declarative inputs and a CLI construction recipe; execute no experiment."""

import argparse
import json
from dataclasses import replace
from pathlib import Path

from edsl.examples.shared_state.machine_primitives.double_auction import build_machine
from edsl.sharedstate import current, field, filter_items, local


def prepare(output, cycles=8, seed=1729):
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    traders = [name for i in range(4) for name in (f"B{i}", f"S{i}")]
    accounts = {
        name: {
            "cash": 5000 if name.startswith("B") else 0,
            "inventory": 0 if name.startswith("B") else 100,
        }
        for name in traders
    }
    machine = replace(
        build_machine(accounts),
        view={
            "account": field("market").get("accounts").get(current("trader")),
            "orders": filter_items(
                field("market").get("orders"),
                item="o",
                predicate=local("o").get("status") == "open",
            ),
        },
    )
    (output / "auction.json").write_text(machine.to_json() + "\n")
    commands = []

    def add(*args):
        commands.append(list(map(str, args)))

    def author(*args):
        add("orchestration", "author", *args)

    draft, strategy = output / "draft.json", output / "strategy.json"
    survey = output / "trade.json"
    author("init", "--name", "Eight-trader double auction", "--output", draft)
    for seat, trader in enumerate(traders):
        buy = trader.startswith("B")
        reservation = (75 if buy else 45) + 5 * (seat // 2)
        targets = []
        for visit in range(1, cycles + 1):
            jitter = (seed + seat * 13 + visit * 17) % 9 - 4
            targets.append(
                min(reservation, 35 + min(visit * 5, 40) + jitter)
                if buy
                else max(reservation, 85 - min(visit * 5, 40) + jitter)
            )
        author(
            "participant",
            draft,
            "--name",
            trader,
            "--instruction",
            "Apply the saved quote policy.",
            "--trait",
            "trader=" + json.dumps(trader),
            "--trait",
            "side=" + json.dumps("buy" if buy else "sell"),
            "--trait",
            "targets=" + json.dumps(targets),
        )
    author(
        "participant",
        draft,
        "--name",
        "Settlement",
        "--instruction",
        "Close the market.",
        "--scripted-answer",
        'action="hold"',
        "--scripted-answer",
        "price=0",
    )
    author(
        "state",
        draft,
        "--name",
        "auction",
        "--machine",
        f"market={output / 'auction.json'}",
    )
    add(
        "surveys",
        "create",
        "--question-type",
        "multiple_choice",
        "--question-name",
        "action",
        "--question-text",
        "Choose an order action.",
        "--option",
        "buy",
        "--option",
        "sell",
        "--option",
        "cancel",
        "--option",
        "hold",
        "--output",
        survey,
    )
    add(
        "surveys",
        "add-question",
        survey,
        "--question-type",
        "numerical",
        "--question-name",
        "price",
        "--question-text",
        "Limit price; zero for hold or cancellation.",
    )
    add("state", "init", "--name", "Deterministic quote policy", "--output", strategy)
    add(
        "state",
        "field",
        strategy,
        "--name",
        "visits",
        "--type",
        "integer()",
        "--initial",
        "0",
    )
    add(
        "state",
        "field",
        strategy,
        "--name",
        "answer",
        "--type",
        "map()",
        "--initial",
        "{}",
    )
    add(
        "state", "command", strategy, "--name", "decide", "--input", "observation=any()"
    )
    obs = 'arg("observation")'
    traits = f'get(get({obs},"participant"),"traits")'
    view = f'get(get({obs},"shared_state"),"market")'
    side = f'get({traits},"side")'
    orders = f'get({view},"orders")'
    own = f'length(filter_items({orders},item="o",predicate=get(local("o"),"trader")==get({traits},"trader")))>0'
    target = f'at(get({traits},"targets"),field("visits"))'
    better = f'choose({side}=="buy",get(local("o"),"price")<local("p"),get(local("o"),"price")>local("p"))'
    best = f'fold({orders},{target},item="o",accumulator="p",body=choose((get(local("o"),"side")!={side}) and ({better}),get(local("o"),"price"),local("p")))'
    no_funds = f'choose({side}=="buy",get(get({view},"account"),"cash")<local("price"),get(get({view},"account"),"inventory")<1)'
    action = f'choose({own},"cancel",choose({no_funds},"hold",{side}))'
    answer = f'let("price",{best},let("action",{action},record(action=local("action"),price=choose((local("action")=="cancel") or (local("action")=="hold"),0,local("price")))))'
    add("state", "effect", strategy, "--command", "decide", "--set", "answer", answer)
    add(
        "state",
        "effect",
        strategy,
        "--command",
        "decide",
        "--set",
        "visits",
        'field("visits")+1',
    )
    add("state", "view", strategy, "--field", 'answers=field("answer")')
    previous = None
    for period in range(1, cycles + 1):
        start = (seed + period) % 8
        for trader in traders[start:] + traders[:start]:
            step = f"round-{period}-{trader}"
            args = [
                "step",
                draft,
                "--name",
                step,
                "--participant",
                trader,
                "--survey",
                survey,
                "--private",
            ]
            if previous:
                args += ["--after", previous]
            author(*args)
            author(
                "state-read",
                draft,
                "--step",
                step,
                "--state",
                "auction",
                "--machine",
                "market",
                "--scope",
                "market",
            )
            author(
                "state-write",
                draft,
                "--step",
                step,
                "--state",
                "auction",
                "--machine",
                "market",
                "--scope",
                "market",
                "--command",
                "submit",
                "--input-trait",
                "trader=trader",
                "--input-answer",
                "action=action",
                "--input-answer",
                "price=price",
                "--input-json",
                f"round={period}",
            )
            previous = step
    author(
        "step",
        draft,
        "--name",
        "close",
        "--participant",
        "Settlement",
        "--survey",
        survey,
        "--after",
        previous,
    )
    author(
        "state-write",
        draft,
        "--step",
        "close",
        "--state",
        "auction",
        "--machine",
        "market",
        "--scope",
        "market",
        "--command",
        "$close",
    )
    author("build", draft, "--output", output / "unbound.json")
    args = [
        "orchestration",
        "players",
        "set",
        "--file",
        output / "unbound.json",
        "--machine",
        strategy,
        "--output",
        output / "experiment.json",
    ]
    for trader in traders:
        args += ["--participant", trader]
    add(*args)
    (output / "commands.jsonl").write_text(
        "".join(json.dumps(c) + "\n" for c in commands)
    )
    (output / "parameters.json").write_text(
        json.dumps({"cycles": cycles, "seed": seed, "traders": traders}, indent=2)
        + "\n"
    )
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True)
    parser.add_argument("--cycles", type=int, default=8)
    parser.add_argument("--seed", type=int, default=1729)
    args = parser.parse_args()
    if not 8 <= args.cycles <= 24:
        parser.error(
            "cycles must be 8–24 to exercise settlement within a bounded workload"
        )
    print(prepare(args.output, args.cycles, args.seed))
