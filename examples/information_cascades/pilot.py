"""Run matched urn histories and isolated probes against shared-state boards."""

import argparse
import json
import random
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from edsl.sharedstate import (
    Command,
    Machine,
    Runtime,
    StateType as T,
    append,
    arg,
    constant,
    current_value,
    field,
    require,
    state_field,
)
from examples.multi_agent_experiments.participants import model_action
from examples.multi_agent_experiments.runner import diff, read, save

PATHS = ("RRBBBBB", "BBRRRRR", "RBRBBBB", "BRBRRRR")
RULES = ("private", "choices", "transparent")
PROBES = (3, 7)
FLIP = {"R": "B", "B": "R"}
INSTRUCTIONS = (
    "An urn is selected once, red-majority or blue-majority with equal prior probability. "
    "Urn R contains two red balls and one blue ball. Urn B contains one red ball and two blue balls. "
    "Each agent in order observes one private draw with replacement from that same urn "
    "and predicts which urn was selected. R means red and B means blue. "
    "All agents have the same instructions and visibility rule. If present, predictions "
    "and draws list all earlier agents' guesses and actual ball colors respectively, in order. "
    "Your draw is in my_draw. You earn one point only if your own prediction is correct. "
    "Choose the urn you think is more likely. Return just your prediction."
)


def machine(path, rule):
    if rule not in RULES or not path or set(path) - set(FLIP):
        raise ValueError("Invalid rule or path")
    people = [f"Agent{i+1}" for i in range(len(path))]
    actor = current_value("name", "")
    draw = constant("colors").get(actor)
    n = field("predictions").length()
    view = {"my_draw": draw}
    if rule != "private":
        view["predictions"] = field("predictions")
    if rule == "transparent":
        view["draws"] = field("draws")
    m = Machine(
        name="Urn",
        constants=dict(order=people, colors=dict(zip(people, path))),
        fields={k: state_field(T.sequence(), []) for k in ("draws", "predictions")},
        commands={
            "predict": Command(
                inputs={"prediction": T.choice(["R", "B"])},
                effects=(
                    require(n < len(path), code="finished"),
                    require(constant("order").at(n) == actor, code="wrong_actor"),
                    append("predictions", arg("prediction")),
                    append("draws", draw),
                ),
            )
        },
        view=view,
        complete_when=n == len(path),
    )
    m.validate()
    return m


def packet(rt, m, state, actor):
    view = rt.render_view(m, state, current={"name": actor})
    return dict(
        agent=actor,
        instructions=INSTRUCTIONS,
        view=json.loads(json.dumps(view)),
        response={"prediction": "R or B"},
    )


def execute(path, rule, root, decide):
    folder = root / path
    dest = folder / f"{rule}.json"
    rt = Runtime()
    m = machine(path, rule)
    log = dict(machine=m.to_dict(), events=[])
    state = rt.initial_state(m)
    saved = read(dest) if dest.exists() else {}
    if saved and saved["machine"] != log["machine"]:
        raise ValueError(f"Machine mismatch in {dest}")
    prior = saved.get("events", [])

    def record(turn, kind, board, before):
        agent = f"Agent{turn}"
        req = packet(rt, board, before, agent)
        event = dict(turn=turn, kind=kind, request=req)
        index = len(log["events"])
        if index < len(prior):
            old = prior[index]
            if any(old[k] != v for k, v in event.items()):
                raise ValueError(f"Input mismatch in {dest}")
            raw = old["raw"]
        else:
            if "state" in saved:
                raise ValueError(f"Truncated archive in {dest}")
            raw = decide(req)
        event["raw"] = raw
        action = json.loads(raw)
        if (
            not isinstance(action, dict)
            or set(action) != {"prediction"}
            or action["prediction"] not in FLIP
        ):
            raise ValueError(f"Unexpected answer at {dest} {turn} {kind}: {raw!r}")
        result = rt.execute(board, before, "predict", action, current={"name": agent})
        event["status"] = result.event["status"]
        if event["status"] != "applied":
            raise ValueError(event)
        log["events"].append(event)
        if index < len(prior):
            if prior[index] != event:
                raise ValueError("Event mismatch")
        else:
            save(dest, log)
        return result.state

    for turn in range(1, len(path) + 1):
        before = state
        state = record(turn, "main", m, before)
        if turn in PROBES:
            # The branch has the same past and differs only in the current private draw.
            alternative = path[: turn - 1] + FLIP[path[turn - 1]] + path[turn:]
            boards = {"repeat": m, "flip": machine(alternative, rule)}
            kinds = list(boards)
            random.Random(f"{path}/{rule}/{turn}").shuffle(kinds)
            for kind in kinds:
                record(turn, kind, boards[kind], before)
    if not rt.complete(m, state) or len(log["events"]) < len(prior):
        raise ValueError("Incomplete or extra events")
    log["state"] = state
    if "state" in saved and log != saved:
        raise ValueError(f"Final state mismatch in {dest}")
    if log != saved:
        save(dest, log)
    return log


def plan(model):
    return dict(
        model=model,
        paths=list(PATHS),
        rules=list(RULES),
        probes=list(PROBES),
        instructions=INSTRUCTIONS,
        driver="codex",
        order_seed=42,
    )


def prepare(root, model, resume):
    if resume:
        if read(root / "plan.json") != plan(model):
            raise ValueError("Plan mismatch")
    else:
        root.mkdir(exist_ok=False, parents=True)
        save(root / "plan.json", plan(model))
    for path in PATHS:
        folder = root / path
        folder.mkdir(exist_ok=True)
        for a, b in zip(RULES, RULES[1:]):
            file = folder / f"{a}-to-{b}.diff"
            change = diff({arm: machine(path, arm) for arm in (a, b)})
            if file.exists() and file.read_text() != change:
                raise ValueError("Machine diff mismatch")
            file.write_text(change)


def run(root, model, workers, resume):
    prepare(root, model, resume)

    def decide(req):
        for i in range(3):
            try:
                return model_action("codex", req, model)
            except (subprocess.TimeoutExpired, subprocess.CalledProcessError):
                if i == 2:
                    raise
                time.sleep(10 * (i + 1))

    def play(pair):
        log = execute(*pair, root, decide)
        print(
            json.dumps(dict(path=pair[0], rule=pair[1], events=len(log["events"]))),
            flush=True,
        )

    pairs = [(p, r) for p in PATHS for r in RULES]
    random.Random(42).shuffle(pairs)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(play, pairs))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--model", default="gpt-6.3-astra")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--resume", action="store_true")
    run(**vars(parser.parse_args()))
