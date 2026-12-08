"""Opt-in public payoff tables sourced from native two-player outcome data."""

from itertools import product
import math

from jinja2 import Environment, meta


def _sources(expression):
    """Native submission lists, optionally concatenated for sequential players."""
    if expression.op == "step_submissions":
        return [expression.options["step_name"]]
    if expression.op == "add":
        return [name for arg in expression.args for name in _sources(arg)]
    raise ValueError("Payoff tables require native step submissions")


def _binding(experiment, step_name, spec):
    step = experiment.workflow.step(step_name)
    if not isinstance(spec, dict) or set(spec) != {
        "question",
        "outcome",
        "field",
        "title",
    }:
        raise ValueError(
            "Payoff-table bindings require question, outcome, field and title"
        )
    derived = next(
        (d for d in experiment.workflow.derived_values if d.name == spec["outcome"]),
        None,
    )
    expression = derived.fields.get(spec["field"]) if derived else None
    if (
        expression is None
        or expression.op != "payoff_matrix"
        or len(expression.args) != 1
        or step_name not in _sources(expression.args[0])
        or expression.options.get("question_name") != spec["question"]
    ):
        raise ValueError("Payoff table must reference this step’s native payoff_matrix")
    question = next(
        (q for q in step.survey.questions if q.question_name == spec["question"]), None
    )
    if question is None or question.question_type != "multiple_choice":
        raise ValueError("Payoff tables require a multiple-choice decision")
    choices = question.question_options
    codes = expression.options.get("action_codes")
    sources = [experiment.workflow.step(name) for name in _sources(expression.args[0])]
    players = sorted(
        a.name
        for source in sources
        for a in experiment.agents
        if source.assignee.matches(a.traits)
    )
    if (
        len(choices) != 2
        or not all(isinstance(v, str) for v in choices)
        or len(players) != 2
        or len(set(players)) != 2
        or not isinstance(codes, dict)
        or set(codes) != set(choices)
    ):
        raise ValueError(
            "Payoff tables require two players, two choices and explicit action codes"
        )
    for source in sources:
        other_question = next(
            (q for q in source.survey.questions if q.question_name == spec["question"]),
            None,
        )
        if (
            other_question is None
            or other_question.question_type != "multiple_choice"
            or other_question.question_options != choices
        ):
            raise ValueError(
                "All matrix decision sources must use the same action choices"
            )
    matrix = expression.options["matrix"]
    for row, col in product(choices, repeat=2):
        pair = matrix.get(codes[row] + codes[col])
        if (
            not isinstance(pair, (list, tuple))
            or len(pair) != 2
            or any(type(v) not in (int, float) or not math.isfinite(v) for v in pair)
        ):
            raise ValueError(
                "Each payoff-table cell requires two finite numeric payoffs"
            )
    if not isinstance(spec["title"], str) or not spec["title"].strip():
        raise ValueError("Payoff tables require a title")
    if meta.find_undeclared_variables(Environment().parse(spec["title"])) - {
        "participant"
    }:
        raise ValueError("Payoff-table titles may reference only participant traits")
    return question, expression, players


def validate_presentation(experiment, config):
    if (
        not isinstance(config, dict)
        or set(config) - {"version", "renderer", "steps", "feedback", "experience"}
        or not {"version", "renderer", "steps"}.issubset(config)
        or type(config["version"]) is not int
        or config["version"] != 1
        or config["renderer"] != "payoff-matrix"
        or not isinstance(config["steps"], dict)
        or not config["steps"]
    ):
        raise ValueError("Invalid payoff-matrix presentation version 1")
    for step_name, spec in config["steps"].items():
        _binding(experiment, step_name, spec)
    if not isinstance(config.get("feedback", {}), dict):
        raise ValueError("Matrix feedback must be a mapping")
    for step_name, spec in config.get("feedback", {}).items():
        _feedback_binding(experiment, config, step_name, spec)
    from .matrix_experience import validate_experience

    validate_experience(experiment, config)


def _feedback_binding(experiment, config, step_name, spec):
    step = experiment.workflow.step(step_name)
    if not isinstance(spec, dict) or set(spec) != {
        "decision_step",
        "question",
        "title",
        "explanations",
    }:
        raise ValueError("Invalid matrix feedback binding")
    if spec != step.metadata.get("matrix_feedback"):
        raise ValueError(
            "Matrix feedback must be declared in the experiment definition"
        )
    source_name = spec["decision_step"]
    if source_name not in step.after or source_name not in config["steps"]:
        raise ValueError("Matrix feedback requires its completed decision dependency")
    _, expression, players = _binding(
        experiment, source_name, config["steps"][source_name]
    )
    source_names = _sources(expression.args[0])
    if not set(source_names).issubset(step.after):
        raise ValueError("Matrix feedback requires all completed decision dependencies")
    sources = [experiment.workflow.step(name) for name in source_names]
    recipients = [a for a in experiment.agents if step.assignee.matches(a.traits)]
    if sorted(a.name for a in recipients) != players or any(
        source.output_visibility is not None
        and not any(s.matches(a.traits) for s in source.output_visibility)
        for source in sources
        for a in recipients
    ):
        raise ValueError(
            "Matrix feedback requires explicit visibility of both choices for its players"
        )
    if (
        len(step.survey.questions) != 1
        or step.survey.questions[0].question_name != spec["question"]
        or step.survey.questions[0].question_options != ["Continue"]
    ):
        raise ValueError("Matrix feedback requires a single Continue acknowledgement")
    explanations = spec["explanations"]
    if not isinstance(explanations, dict) or set(explanations) != set(
        expression.options["matrix"]
    ):
        raise ValueError("Declare feedback for every matrix outcome")
    for explanation in explanations.values():
        if (
            not isinstance(explanation, dict)
            or set(explanation) != {"title", "text"}
            or not all(isinstance(v, str) and v.strip() for v in explanation.values())
        ):
            raise ValueError("Outcome feedback requires a title and explanatory text")
    if not isinstance(spec["title"], str) or not spec["title"].strip():
        raise ValueError("Matrix feedback requires a title")


def matrix_presentation(experiment):
    steps = {}
    for derived in experiment.workflow.derived_values:
        for field, expression in derived.fields.items():
            if expression.op != "payoff_matrix":
                continue
            if len(expression.args) != 1:
                continue
            for name in _sources(expression.args[0]):
                if name in steps:
                    raise ValueError(
                        "Choose one explicit payoff-table binding per step"
                    )
                step = experiment.workflow.step(name)
                question = next(
                    q
                    for q in step.survey.questions
                    if q.question_name == expression.options["question_name"]
                )
                text = question.question_text
                title = step.metadata.get("matrix_title") or (
                    text.split("Choose privately.", 1)[0] + "Choose privately."
                    if "Choose privately." in text
                    else "Choose privately."
                )
                steps[name] = {
                    "question": question.question_name,
                    "outcome": derived.name,
                    "field": field,
                    "title": title,
                }
    config = {"version": 1, "renderer": "payoff-matrix", "steps": steps}
    feedback = {
        step.name: step.metadata["matrix_feedback"]
        for step in experiment.workflow.steps
        if "matrix_feedback" in step.metadata
    }
    if feedback:
        config["feedback"] = feedback
    if "matrix_experience" in experiment.metadata:
        from copy import deepcopy

        config["experience"] = deepcopy(experiment.metadata["matrix_experience"])
    validate_presentation(experiment, config)
    return config


def attach_tables(runtime, result):
    from .rendering import WorkflowTemplateRenderer

    for item in result["items"]:
        saved = runtime.store.rendered_item(item["id"])
        stems = runtime.store.question_stems(item["id"])
        if saved and saved.get("participant_history") and stems:
            item["participant_history"] = [
                {key: entry[key] for key in ("question_text", "answer")}
                for entry in saved["participant_history"]
            ]
            for displayed in item["questions"]:
                if displayed["question_name"] in stems:
                    displayed["display_text"] = stems[displayed["question_name"]]
        feedback = runtime.presentation.get("feedback", {}).get(item["step"])
        decision_step = feedback["decision_step"] if feedback else item["step"]
        spec = runtime.presentation["steps"].get(decision_step)
        if spec is None:
            continue
        question, expression, players = _binding(
            runtime.experiment, decision_step, spec
        )
        index = players.index(result["participant"])
        choices = question.question_options
        matrix, codes = expression.options["matrix"], expression.options["action_codes"]
        # Rows are always the viewer's action. Transpose the native matrix for
        # player two, then reorder each payoff pair to (viewer, other player).
        cells = []
        for row in choices:
            cells.append([])
            for col in choices:
                actions = (row, col) if index == 0 else (col, row)
                values = matrix[codes[actions[0]] + codes[actions[1]]]
                cells[-1].append([values[index], values[1 - index]])
        agent = runtime.agents[result["participant"]]
        peer = runtime.agents[players[1 - index]]
        peer_label = (
            "LLM"
            if runtime.experiment.execution_plan.resolve(peer.traits).kind == "llm"
            else "Other player"
        )
        title = WorkflowTemplateRenderer().render_string(
            spec["title"], {"participant": {**agent.traits, "name": agent.name}}
        )
        if feedback:
            _feedback_binding(
                runtime.experiment, runtime.presentation, item["step"], feedback
            )
            # render_history returns only settled steps; apply the same native
            # output-visibility authorization checked above before using them.
            _, submissions = runtime.store.render_history(runtime.instance_id)
            choices_by_player = {
                s["participant_id"]: s["answers"][question.question_name]
                for source_name in _sources(expression.args[0])
                for s in submissions.get(source_name, [])
            }
            if set(choices_by_player) != set(players):
                continue
            own_choice, peer_choice = (
                choices_by_player[agent.name],
                choices_by_player[peer.name],
            )
            key = "".join(codes[choices_by_player[p]] for p in players)
            pair = expression.options["matrix"][key]
            item["matrix_feedback"] = {
                "round_label": feedback["title"],
                **feedback["explanations"][key],
                "own_choice": own_choice,
                "peer_choice": peer_choice,
                "own_payoff": pair[index],
                "peer_payoff": pair[1 - index],
                "peer_label": peer_label,
                "rows": list(choices),
                "columns": list(choices),
                "cells": cells,
                "selected_row": choices.index(own_choice),
                "selected_column": choices.index(peer_choice),
            }
            continue
        for displayed in item["questions"]:
            if displayed["question_name"] == spec["question"]:
                displayed["payoff_table"] = {
                    "title": title,
                    "rows": list(choices),
                    "columns": list(choices),
                    "cells": cells,
                    "row_label": f"You (Player {index+1})",
                    "column_label": f"{peer_label} (Player {2-index})",
                    "caption": "Payoffs: (you, other player)",
                    "feedback_disclosure": any(
                        f["decision_step"] == decision_step
                        for f in runtime.presentation.get("feedback", {}).values()
                    ),
                }
    _attach_progress(runtime, result)
    from .matrix_experience import attach_experience

    attach_experience(runtime, result)


def _attach_progress(runtime, result):
    """Sum each disclosed outcome once; never include an unreleased decision."""
    participant = result["participant"]
    agent = runtime.agents[participant]
    own_items = {
        i["step_name"]: i
        for i in runtime.store.items(runtime.instance_id)
        if i["participant_id"] == participant
    }
    _, submissions = runtime.store.render_history(runtime.instance_id)
    rounds, seen = [], set()
    peer_label = None
    for step in runtime.experiment.workflow.steps:
        spec = runtime.presentation.get("feedback", {}).get(step.name)
        if spec is None or not step.assignee.matches(agent.traits):
            continue
        _feedback_binding(runtime.experiment, runtime.presentation, step.name, spec)
        decision = runtime.presentation["steps"][spec["decision_step"]]
        question, expression, players = _binding(
            runtime.experiment, spec["decision_step"], decision
        )
        index = players.index(participant)
        peer = runtime.agents[players[1 - index]]
        peer_label = (
            "LLM"
            if runtime.experiment.execution_plan.resolve(peer.traits).kind == "llm"
            else "Other player"
        )
        item = own_items.get(step.name)
        if item is None or item["status"] not in {"ready", "in_progress", "completed"}:
            continue
        saved = runtime.store.rendered_item(item["id"])
        if saved is None:
            continue
        outcome = (decision["outcome"], decision["field"])
        if outcome in seen:
            continue
        choices = {
            s["participant_id"]: s["answers"][question.question_name]
            for source in _sources(expression.args[0])
            for s in submissions.get(source, [])
        }
        if set(choices) != set(players):
            continue
        codes = expression.options["action_codes"]
        values = expression.options["matrix"][
            "".join(codes[choices[p]] for p in players)
        ]
        feedback_text = next(
            q["question_text"]
            for q in saved["survey"]["questions"]
            if q.get("question_name") == spec["question"]
        )
        rounds.append(
            {
                "label": spec["title"],
                "own_choice": choices[participant],
                "peer_choice": choices[peer.name],
                "own_payoff": values[index],
                "peer_payoff": values[1 - index],
                "feedback": feedback_text,
            }
        )
        seen.add(outcome)
    if peer_label is not None:
        result["game_progress"] = {
            "own_total": sum(r["own_payoff"] for r in rounds),
            "peer_total": sum(r["peer_payoff"] for r in rounds),
            "peer_label": peer_label,
            "rounds": rounds,
        }
