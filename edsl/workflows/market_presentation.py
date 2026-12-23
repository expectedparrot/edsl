"""Data-only market presentation over declared participant views.

An optional presentation sidecar changes delivery, never pinned experiment rules.
"""

from copy import deepcopy
import json
import re

from edsl.sharedstate import resolve_read
from edsl.sharedstate.steps import StepContext

FIELDS = (
    "cash",
    "inventory",
    "dividends_received",
    "bids",
    "asks",
    "your_order",
    "trade_prices",
    "your_result",
    "actions_left",
    "active_traders",
    "closed",
    "last_dividend",
    "dividend_options",
    "mean_dividend",
    "remaining_value",
    "history",
)


def _plain_acknowledgement(step):
    questions = step.survey.questions
    return (
        len(questions) == 1
        and questions[0].question_type == "multiple_choice"
        and isinstance(questions[0].question_options, list)
        and len(questions[0].question_options) == 1
        and isinstance(questions[0].question_options[0], str)
        and bool(questions[0].question_options[0].strip())
        and "{{" not in questions[0].question_options[0]
        and "{%" not in questions[0].question_options[0]
        and not step.reads
        and not step.writes
        and not step.metadata.get("live_observation")
    )


def market_presentation(experiment):
    """Generate a portable sidecar for the continuous asset template's step roles."""
    steps = {}
    for step in experiment.workflow.steps:
        match = re.fullmatch(
            r"g\d+-r(\d+)-(ready|feedback|trader-\d+-action-\d+)", step.name
        )
        if not match and _plain_acknowledgement(step):
            steps[step.name] = {"phase": "acknowledgement"}
            continue
        if not match or len(step.reads) != 1:
            raise ValueError("This preset requires continuous asset-market steps")
        phase = match[2] if match[2] in {"ready", "feedback"} else "trade"
        steps[step.name] = {
            "phase": phase,
            "period": int(match[1]),
            "target": step.reads[0].target,
        }
    version = 2 if any(s["phase"] == "acknowledgement" for s in steps.values()) else 1
    config = {"version": version, "renderer": "asset-market", "steps": steps}
    validate_presentation(experiment, config)
    return config


def validate_presentation(experiment, config):
    if (
        not isinstance(config, dict)
        or set(config) != {"version", "renderer", "steps"}
        or type(config["version"]) is not int
        or config["version"] not in {1, 2}
        or config["renderer"] != "asset-market"
        or not isinstance(config["steps"], dict)
        or set(config["steps"]) != {s.name for s in experiment.workflow.steps}
    ):
        raise ValueError("Invalid market presentation version 1 or 2")
    market_steps = 0
    for step in experiment.workflow.steps:
        spec = config["steps"][step.name]
        if isinstance(spec, dict) and spec.get("phase") == "acknowledgement":
            if (
                config["version"] != 2
                or set(spec) != {"phase"}
                or not _plain_acknowledgement(step)
            ):
                raise ValueError(f"Invalid plain acknowledgement: {step.name}")
            continue
        market_steps += 1
        if (
            not isinstance(spec, dict)
            or set(spec) != {"phase", "period", "target"}
            or spec["phase"] not in {"ready", "trade", "feedback"}
            or type(spec["period"]) is not int
            or spec["period"] < 1
            or sum(r.target == spec["target"] for r in step.reads) != 1
        ):
            raise ValueError(f"Invalid presentation binding: {step.name}")
        questions = {q.question_name: q for q in step.survey.questions}
        expected = {
            "ready": {"ready"},
            "trade": {"action", "price"},
            "feedback": {"acknowledge"},
        }[spec["phase"]]
        if set(questions) != expected:
            raise ValueError(f"Unsupported market form: {step.name}")
        if spec["phase"] != "trade":
            question = next(iter(questions.values()))
            option = "Ready" if spec["phase"] == "ready" else "Continue"
            if (
                question.question_type != "multiple_choice"
                or question.question_options != [option]
            ):
                raise ValueError(
                    "Market acknowledgements require their single literal option"
                )
        if spec["phase"] == "trade":
            if (
                questions["action"].question_type != "multiple_choice"
                or set(questions["action"].question_options)
                != {"Buy", "Sell", "Cancel", "Finish"}
                or questions["price"].question_type != "numerical"
                or spec["target"]
                not in step.metadata.get("live_observation", {}).get("targets", [])
            ):
                raise ValueError(
                    "Trading requires Buy/Sell/Cancel/Finish and a live view"
                )
    if not market_steps:
        raise ValueError("Market presentation requires at least one market phase")


def attach_market(runtime, result, own):
    """Project only a reached step's declared view using the authenticated actor.

    Completed steps may be watched; blocked/future steps are never readable here.
    Active decisions retain an immutable observation of exactly the displayed data.
    """
    config = runtime.presentation
    visible = result["items"][0] if result["items"] else None
    order = {s.name: n for n, s in enumerate(runtime.experiment.workflow.steps)}
    if visible:
        item = next(i for i in own if i["id"] == visible["id"])
    else:
        item = next(
            (
                i
                for i in sorted(own, key=lambda i: order[i["step_name"]], reverse=True)
                if i["status"]
                in {"completed", "in_progress", "failed", "committing", "superseded"}
                and runtime.store.rendered_item(i["id"]) is not None
            ),
            None,
        )
        if item is None:
            return
    spec = config["steps"][item["step_name"]]
    if spec["phase"] == "acknowledgement":
        # Use only the already rendered question. Do not read a future market
        # step or publish account values before the protocol makes them visible.
        result["acknowledgement"] = {"watching": visible is None}
        return
    step = runtime.experiment.workflow.step(item["step_name"])
    agent = runtime.store.participant(item["instance_id"], item["participant_id"])
    context = StepContext(
        {},
        item["id"],
        agent_traits={**agent.get("traits", {}), "name": item["participant_id"]},
    )
    read = next(r for r in step.reads if r.target == spec["target"])
    observed = runtime.coordinator._backend(read.state_id).read(
        resolve_read(read, context)
    )
    source = (
        runtime.store.rendered_item(item["id"])["shared_state"][spec["target"]]
        if spec["phase"] == "feedback"
        else observed.value
    )
    values = json.loads(
        json.dumps({key: source[key] for key in FIELDS if key in source})
    )
    panel = {
        "phase": spec["phase"],
        "period": spec["period"],
        "periods": max(s["period"] for s in config["steps"].values() if "period" in s),
        "watching": visible is None,
        "values": values,
    }
    deadline = runtime.store.deadline(item["id"])
    if deadline:
        panel["due_at"] = deadline["due_at"]
    result["market"] = panel
    if visible and "observation" in visible:
        previous = runtime.store.observation(item["id"], visible["observation"]["id"])
        observation = runtime.store.record_observation(
            item["id"],
            display={**previous["display"], "market": panel},
            shared_state={spec["target"]: observed.value},
            state_versions={spec["target"]: observed.version},
        )
        visible["observation"]["id"] = observation["id"]
