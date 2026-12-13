"""Blind mixed-strategy model A against a scripted B, with resumable private records."""

import json
import secrets
from collections import Counter
from pathlib import Path
from jinja2 import Template
from edsl import Agent, Model, QuestionDistribution, QuestionMultipleChoice
from edsl.sharedstate import Runtime
from .money_request import build_machine, LABELS, MEMORY, RULES, ROUNDS

POLICIES = ("nash", "empirical", "fixed19")
NASH = dict(zip(LABELS, (0, 0, 0, 0, 0.25, 0.25, 0.20, 0.15, 0.10, 0.05)))


def opponent(policy, history):
    """Only A's already revealed requests inform the empirical best response."""
    if policy == "nash":
        return NASH.copy()
    if policy == "fixed19":
        target = 19
    elif policy == "empirical":
        counts = Counter(r["A"] for r in history)
        n = len(history)
        # Integer scale avoids breaking exact ties by floating-point noise.
        target = max(range(11, 21), key=lambda k: (k * n + 20 * counts[k + 1], k))
    else:
        raise ValueError(policy)
    return {k: float(int(k) == target) for k in LABELS}


def question(view):
    n = len(view["history"])
    context = dict(participant=dict(role="A"), shared_state=dict(game=view))
    if n == ROUNDS:
        return QuestionMultipleChoice(
            question_name="acknowledge",
            question_options=["Continue"],
            include_comment=False,
            question_text=Template(
                "You are player A. The match has ended."
                + MEMORY
                + "There is no further decision. Reply with the single word Continue to acknowledge the results."
            ).render(**context),
        )
    return QuestionDistribution(
        question_name="mix",
        question_options=list(LABELS),
        tolerance=1e-12,
        min_support=2,
        include_comment=False,
        question_text=Template(
            RULES
            + MEMORY
            + f"Round {n + 1} of {ROUNDS}. Report your private distribution now."
        ).render(**context),
    )


def run(folder, spec, policy):
    if policy not in POLICIES:
        raise ValueError(policy)
    folder = Path(folder)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    config = folder / "config.json"
    if not config.exists():
        with config.open("x") as f:
            json.dump(dict(spec=spec, policy=policy, seed=secrets.token_hex(24)), f)
    data = json.loads(config.read_text())
    if data["spec"] != spec or data["policy"] != policy:
        raise ValueError("Cannot change an existing match")
    machine = build_machine(data["seed"], scripted_b=True)
    rt = Runtime()
    state = rt.initial_state(machine)
    player = Agent(
        name="A",
        traits={"role": "A"},
        instruction="Play as the designated player and maximize your own total earnings.",
    )
    model = Model(
        spec["model"], service_name=spec["service"], **spec.get("parameters", {})
    )
    for period in range(1, ROUNDS + 2):
        q = question(rt.render_view(machine, state, current={"role": "A"}))
        path = folder / f"{period:02}.json"
        if not path.exists():
            survey = q.to_survey()
            for attempt in range(5):
                result = (
                    survey.by(player)
                    .by(model)
                    .run(
                        cache=False,
                        disable_remote_cache=True,
                        disable_remote_inference=True,
                        stop_on_exceptions=False,
                    )[0]
                    .to_dict()
                )
                if (
                    result["answer"].get(q.question_name) is not None
                    and result["validated_dict"][q.question_name + "_validated"]
                ):
                    tmp = path.with_suffix(".tmp")
                    tmp.write_text(json.dumps(result, allow_nan=False))
                    tmp.replace(path)
                    break
                with (folder / "invalid.jsonl").open("a") as f:
                    print(json.dumps(dict(period=period, result=result)), file=f)
            else:
                raise RuntimeError("No valid answer")
        record = json.loads(path.read_text())
        if (
            q.question_text
            not in record["prompt"][q.question_name + "_user_prompt"]["text"]
        ):
            raise ValueError("Prompt mismatch")
        if period > ROUNDS:
            break
        b = opponent(policy, state["history"])
        for role, mix in [("A", record["answer"]["mix"]), ("B", b)]:
            res = rt.execute(
                machine, state, "submit", dict(player=role, period=period, mix=mix)
            )
            if len(res.state["reports"][role]) != period:
                raise ValueError(res.event)
            state = res.state
        (folder / "progress.json").write_text(json.dumps(state))
    if not rt.complete(machine, state):
        raise ValueError("Incomplete")
    (folder / "complete.json").write_text(json.dumps(state))


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("policy", choices=POLICIES)
    parser.add_argument("output", type=Path)
    parser.add_argument("--model", required=True, help="SERVICE/MODEL")
    parser.add_argument("--parameters", type=json.loads, default={})
    args = parser.parse_args()
    service, name = args.model.split("/", 1)
    run(
        args.output,
        dict(service=service, model=name, parameters=args.parameters),
        args.policy,
    )
