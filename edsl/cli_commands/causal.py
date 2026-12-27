"""Incrementally author causal experiments with no scientist-model call."""

from __future__ import annotations

from functools import wraps
import json
import math
from pathlib import Path
import shlex

import click

from edsl.cli_shared import (
    EXIT_ERROR,
    EXIT_NOT_FOUND,
    EXIT_VALIDATION,
    error,
    output,
    private_output,
)

FILE = click.Path(path_type=Path, dir_okay=False)
SIGN = click.Choice(["positive", "negative", "unknown"])


def _guard(fn):
    @wraps(fn)
    def checked(*args, **kwargs):
        from edsl.base import BaseException as EDSLError

        try:
            return fn(*args, **kwargs)
        except FileNotFoundError as exc:
            error("FILE_NOT_FOUND", str(exc), exit_code=EXIT_NOT_FOUND)
        except OSError as exc:
            error("FILE_ERROR", str(exc), exit_code=EXIT_ERROR)
        except (
            TypeError,
            ValueError,
            KeyError,
            AttributeError,
            OverflowError,
            EDSLError,
        ) as exc:
            error(
                "VALIDATION_ERROR",
                str(exc),
                suggestion="Inspect the design with ep causal show and check the command help.",
                exit_code=EXIT_VALIDATION,
            )

    return checked


def _read(path):
    from edsl.sharedstate.simulation.study import _unique

    data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique)
    if (
        not isinstance(data, dict)
        or data.get("type") not in ("causal_study", "causal_study_draft")
        or data.get("version") != 1
        or data.keys()
        - {"type", "version", "text", "treatments", "decisions", "outcomes", "proposal"}
    ):
        raise ValueError("Expected a version 1 causal study or draft")
    _issues(data)
    return data


def _issues(data):
    from edsl.sharedstate import CausalStudy

    return CausalStudy.draft_issues(
        data["text"], data["treatments"], data["decisions"], data.get("outcomes", [])
    )


def _complete(data):
    from edsl.sharedstate import CausalStudy

    gaps = _issues(data)
    if gaps:
        error(
            "INCOMPLETE_STUDY",
            "Finish the design before using it.",
            details=gaps,
            suggestion="Use ep causal treatment, outcome, decision or path.",
            exit_code=EXIT_VALIDATION,
        )
    return CausalStudy.from_dict({**data, "type": "causal_study"})


def _write(path, text, *, edit=False):
    if not edit and path.exists():
        raise FileExistsError(f"Output already exists: {path}")
    with private_output(path) as temporary:
        temporary.write_text(text, encoding="utf-8")


def _summary(path, data):
    gaps = _issues(data)
    treatments = data["treatments"]
    decisions = data["decisions"]
    runs = math.prod(len(t["levels"]) for t in treatments.values()) if treatments else 0
    return dict(
        path=str(path),
        ready=not gaps,
        issues=gaps,
        treatments=list(treatments),
        decisions=[d["name"] for d in decisions],
        outcomes=[d["name"] for d in data.get("outcomes", [])],
        runs=runs,
        participant_decisions=runs * len(decisions),
    )


def _save(path, data, *, edit=False):
    summary = _summary(path, data)
    if summary["ready"]:
        data = _complete(data).to_dict()
    else:
        data["type"] = "causal_study_draft"
    _write(path, json.dumps(data, indent=2, allow_nan=False) + "\n", edit=edit)
    output(summary)


def _pairs(items):
    values = dict(items)
    if len(values) != len(items):
        raise ValueError("Repeated name or option label")
    return values


def _number(text):
    value = json.loads(text)
    if type(value) not in (float, int) or not math.isfinite(value):
        raise ValueError(f"Expected finite number, got {text!r}")
    return value


def _levels(text):
    return [_number(token.strip()) for token in text.split(",")]


def _measure(data, name):
    for d in data.get("outcomes") or data["decisions"]:
        if d["name"] == name:
            return d
    raise ValueError(f"Unknown decision or outcome {name}")


def _edit(fn):
    """Shared mutation contract. A new output path branches the design."""

    @click.argument("path", type=FILE)
    @click.option(
        "-o",
        "--output",
        "dest",
        type=FILE,
        help="Save a new variant. Default updates PATH atomically.",
    )
    @_guard
    @wraps(fn)
    def edit(path, dest, **kwargs):
        data = _read(path)
        fn(data, **kwargs)
        _save(dest or path, data, edit=dest is None)

    return edit


@click.group(invoke_without_command=True)
@click.pass_context
def causal(ctx):
    """Design causal studies of participant decisions or simulation outcomes."""
    if ctx.invoked_subcommand is None:
        output(
            dict(
                commands=sorted(causal.commands),
                help="Start with ep causal init --help. Only ep state run-plan executes a plan.",
            )
        )


@causal.command()
@click.argument("path", type=FILE)
@click.option("--hypothesis", required=True)
@_guard
def init(path, hypothesis):
    """Start a new local JSON draft with a verbal hypothesis."""
    _save(
        path,
        dict(
            text=hypothesis,
            treatments={},
            decisions=[],
            version=1,
            type="causal_study_draft",
        ),
    )


@causal.command()
@_edit
@click.argument("name")
@click.option(
    "--levels", help="Comma-separated numeric treatment levels, e.g. 10,15,20,25."
)
@click.option(
    "--description", help="Meaning and units shown to actors observing this treatment."
)
def treatment(data, name, levels, description):
    """Add an independently varied treatment or change its specified fields."""
    t = data["treatments"].setdefault(name, {"description": name.replace("_", " ")})
    if levels is not None:
        t["levels"] = _levels(levels)
    if description is not None:
        t["description"] = description


@causal.command()
@_edit
@click.argument("name")
@click.option("--description", help="Meaning and units of the recorded numeric column.")
@click.option(
    "--parent",
    multiple=True,
    type=(str, SIGN),
    help="Treatment or earlier outcome and predicted sign. Repeat for all causes.",
)
def outcome(data, name, description, parent):
    """Measure a final simulation column. Use its exact record name."""
    outcomes = data.setdefault("outcomes", [])
    item = next((d for d in outcomes if d["name"] == name), None)
    if item is None:
        item = dict(name=name, description=name.replace("_", " "), parents={})
        outcomes.append(item)
    if description is not None:
        item["description"] = description
    if parent:
        item["parents"] = _pairs(parent)


@causal.command()
@_edit
@click.argument("name")
@click.option("--actor", help="Role that makes the decision.")
@click.option(
    "--question", help="Instructions for this role, without template variables."
)
@click.option("--description", help="Meaning and units of this outcome.")
@click.option(
    "--observe",
    multiple=True,
    help="Visible treatment or prior action. Repeat for the entire input set.",
)
@click.option(
    "--option",
    multiple=True,
    nargs=2,
    metavar="LABEL NUMBER",
    help="Repeat for all menu labels and numeric values.",
)
@click.option(
    "--parent",
    multiple=True,
    type=(str, SIGN),
    help="Repeat for all signed direct causes. Each must also be observed.",
)
def decision(data, name, actor, question, description, observe, option, parent):
    """Append an actor decision or edit it in place. Supplied lists replace prior lists."""
    d = next((d for d in data["decisions"] if d["name"] == name), None)
    if d is None:
        d = dict(name=name, observes=[], parents={})
        data["decisions"].append(d)
    for key, val in dict(
        actor=actor, question=question, description=description
    ).items():
        if val is not None:
            d[key] = val
    if observe:
        d["observes"] = list(observe)
    if option:
        d["options"] = _pairs([(label, _number(v)) for label, v in option])
    if parent:
        d["parents"] = _pairs(parent)


@causal.command("path")
@_edit
@click.argument("cause")
@click.argument("outcome")
@click.option("--sign", required=True, type=click.Choice([*SIGN.choices, "omit"]))
def edge(data, cause, outcome, sign):
    """Set or omit a causal path without changing who sees the cause."""
    parents = _measure(data, outcome)["parents"]
    if sign == "omit":
        if cause not in parents:
            raise ValueError(f"No path from {cause} to {outcome}")
        del parents[cause]
    else:
        parents[cause] = sign


@causal.command()
@_edit
@click.argument("name")
def remove(data, name):
    """Remove an unused variable. References must be edited first."""
    if name in data["treatments"]:
        del data["treatments"][name]
    else:
        (data.get("outcomes") or data["decisions"]).remove(_measure(data, name))


@causal.command()
@click.argument("path", type=FILE)
@_guard
def show(path):
    """Inspect current fields, decision order, paths and unresolved issues."""
    data = _read(path)
    output({**_summary(path, data), "design": data})


@causal.command()
@click.argument("path", type=FILE)
@click.option(
    "--expect-visible",
    multiple=True,
    nargs=2,
    metavar="DECISION INPUTS",
    help="Repeat for every decision. INPUTS is a comma-separated list.",
)
@click.option("--expect-runs", type=click.IntRange(min=1))
@click.option(
    "--scm",
    type=FILE,
    help="Write the derived structural equations to a new JSON file.",
)
@_guard
def validate(path, expect_visible, expect_runs, scm):
    """Check the complete design, including optional information and size assertions."""
    data = _read(path)
    study = _complete(data)
    if expect_visible:
        study.check_visibility(
            **_pairs(
                [(k, [x.strip() for x in v.split(",")]) for k, v in expect_visible]
            )
        )
    if expect_runs is not None and study.run_count != expect_runs:
        raise ValueError(f"Expected {expect_runs} runs, found {study.run_count}")
    if scm:
        _write(scm, study.scm.to_json())
    output({**_summary(path, data), "paths": study.scm.paths, "scm": scm})


@causal.command()
@click.argument("path", type=FILE)
@click.option(
    "--set",
    "values",
    multiple=True,
    nargs=2,
    metavar="NAME NUMBER",
    help="Treatment or hypothetical decision value. Defaults to first level or option.",
)
@_guard
def preview(path, values):
    """Render each role's question on one hypothetical branch, without inference."""
    from edsl.sharedstate import CausalStudy

    data = _read(path)
    if data.get("outcomes"):
        raise ValueError(
            "Simulation outcomes have no participant prompts. Use ep causal bind."
        )
    treatments, decisions = data["treatments"], data["decisions"]
    case = _pairs([(k, _number(v)) for k, v in values])
    menus = {k: t["levels"] for k, t in treatments.items()}
    menus.update({d["name"]: list(d["options"].values()) for d in decisions})
    for k, v in case.items():
        if k not in menus or v not in menus[k]:
            raise ValueError(f"Unknown variable or unavailable value {k}={v}")
    defaults = sorted(menus.keys() - case.keys())
    case.update({k: menus[k][0] for k in defaults})
    descriptions = {k: t["description"] for k, t in treatments.items()}
    steps = []
    for d in decisions:
        visible = {k: case[k] for k in d["observes"]}
        q = CausalStudy.decision_question(d, descriptions).render(visible)
        steps.append(
            dict(
                actor=d["actor"],
                decision=d["name"],
                visible=visible,
                question=q.question_text,
                options=q.question_options,
            )
        )
        descriptions[d["name"]] = d["description"]
    output(
        dict(hypothetical=case, defaulted=defaults, steps=steps, issues=_issues(data))
    )


@causal.command()
@click.argument("path", type=FILE)
@click.argument("name")
@click.option(
    "--levels", help="Override the assigned decision values, comma-separated."
)
@click.option("-o", "--output", "dest", type=FILE, required=True)
@_guard
def intervene(path, name, levels, dest):
    """Replace an actor decision with externally assigned levels in a new study."""
    study = _complete(_read(path))
    variant = study.intervene(
        name, levels=_levels(levels) if levels is not None else None
    )
    _save(dest, variant.to_dict())


@causal.command()
@click.argument("path", type=FILE)
@click.option("--model", help="One participant model for all roles.")
@click.option("--service")
@click.option(
    "--parameter", multiple=True, help="Model setting KEY=VALUE. Repeat as needed."
)
@click.option(
    "--role-model",
    multiple=True,
    nargs=2,
    metavar="ROLE MODEL_SPEC",
    help="Alternatively, supply a JSON model spec for each role.",
)
@click.option("-o", "--output", "dest", type=FILE, required=True)
@_guard
def plan(path, model, service, parameter, role_model, dest):
    """Build a simulation JSON for ep state run-plan. No participant calls."""
    from edsl import Model
    from .models import _parse_model_parameters, _parse_model_spec

    study = _complete(_read(path))
    if study.outcomes:
        raise ValueError("Use ep causal bind with a simulation plan for this study")
    if role_model:
        if model or service or parameter:
            raise ValueError("Use either --role-model or shared model options")
        participants = {}
        for role, spec in _pairs(role_model).items():
            config = _parse_model_spec(spec)
            if config["connection"]:
                raise ValueError(
                    "Simulation model specs do not support connection overrides"
                )
            participants[role] = Model(
                config["model"], service_name=config["service"], **config["parameters"]
            )
    elif model:
        participants = Model(
            model, service_name=service, **_parse_model_parameters(parameter)
        )
    else:
        raise ValueError("Supply --model or one --role-model per role")
    simulation = study.design(participants)
    _save_plan(dest, simulation, participant_decisions=study.decision_count)


@causal.command()
@click.argument("path", type=FILE)
@click.argument("simulation", type=FILE)
@click.option(
    "--repetitions",
    type=click.IntRange(min=1),
    help="Paired trial seeds per treatment cell. Defaults to the plan's repetitions.",
)
@click.option(
    "--expect-runs",
    type=click.IntRange(min=1),
    help="Check total runs including repetitions before writing.",
)
@click.option(
    "-o",
    "--output",
    "dest",
    type=FILE,
    help="New simulation file. Defaults to PATH with suffix .plan.json.",
)
@_guard
def bind(path, simulation, repetitions, expect_runs, dest):
    """Apply a study's treatment grid to an existing simulation without running it."""
    from edsl.sharedstate import Simulation

    study = _complete(_read(path))
    source = Simulation.from_json(simulation.read_text(encoding="utf-8"))
    bound = study.bind(source)
    if repetitions is not None:
        bound = bound.replicate(repetitions)
    if expect_runs is not None and bound.run_count != expect_runs:
        raise ValueError(f"Expected {expect_runs} runs, found {bound.run_count}")
    _save_plan(
        dest or path.with_suffix(".plan.json"),
        bound,
        source=simulation,
        cells=study.run_count,
        repetitions=bound.repetitions,
        treatments=bound.axes,
        outcomes=list(study.scm.paths),
    )


def _save_plan(dest, simulation, **details):
    _write(dest, simulation.to_json())
    output(
        dict(
            path=dest,
            runs=simulation.run_count,
            **details,
            roles=list(simulation.machines),
            next_command=shlex.join(
                [
                    "ep",
                    "state",
                    "run-plan",
                    str(dest),
                    "--backend",
                    "rust",
                    "-o",
                    str(dest.with_suffix(".runs.json")),
                ]
            ),
        )
    )


@causal.command()
@click.argument("path", type=FILE)
@click.argument("results", type=FILE)
@click.option(
    "--cells",
    is_flag=True,
    help="Include counts and outcome means by treatment combination.",
)
@click.option(
    "--allow-partial",
    is_flag=True,
    help="Report rank-deficient equations and retain the others.",
)
@click.option("-o", "--output", "dest", type=FILE, required=True)
@_guard
def fit(path, results, allow_partial, cells, dest):
    """Estimate the study's equations from saved SimulationResults."""
    from edsl.sharedstate import SimulationResults

    study = _complete(_read(path))
    observations = SimulationResults.from_json(results.read_text(encoding="utf-8"))
    fitted = study.scm.fit(observations, allow_partial=allow_partial)
    summaries = {}
    if cells:
        from statistics import fmean

        groups = {}
        for row in observations.rows["runs"]:
            key = tuple(row["param." + k] for k in study.treatments)
            groups.setdefault(key, []).append(row)
        summaries["cells"] = [
            dict(
                treatments=dict(zip(study.treatments, key)),
                runs=len(rows),
                means={k: fmean(r[k] for r in rows) for k in fitted.scm.paths},
            )
            for key, rows in groups.items()
        ]
    _write(dest, fitted.to_json())
    output(
        dict(
            path=dest,
            runs=fitted.n,
            effects=fitted.effects.to_dicts(),
            covariance=fitted.covariance,
            **summaries,
            issues=fitted.issues,
        )
    )


@causal.command()
@click.argument("path", type=FILE)
@click.option(
    "--runs",
    multiple=True,
    required=True,
    type=(str, FILE),
    metavar="LABEL FILE",
    help="Saved SimulationResults. Repeat to compare models. First label is the reference.",
)
@click.option(
    "--treatment",
    required=True,
    help="Compare levels of this treatment, holding other axes fixed.",
)
@click.option(
    "--baseline", help="Numeric reference level. Defaults to the first declared level."
)
@click.option(
    "--tolerance",
    type=float,
    default=0.0,
    help="Absolute change counted as unchanged, in outcome units.",
)
@click.option(
    "-o",
    "--output",
    "dest",
    type=FILE,
    required=True,
    help="New .json comparison or self-contained .html explorer.",
)
@click.option(
    "--history",
    is_flag=True,
    help="Include declared numeric outcomes at every recorded round.",
)
@click.option(
    "--patterns",
    is_flag=True,
    help="Return counts of joint directions across outcomes within each trial.",
)
@_guard
def compare(path, runs, treatment, baseline, tolerance, history, patterns, dest):
    """Match experimental runs by seed and report changes from a common baseline."""
    from edsl.sharedstate import SimulationResults

    study = _complete(_read(path))
    suffix = dest.suffix.lower()
    if suffix not in (".json", ".html"):
        raise ValueError("Choose a .json or .html comparison output")
    sources = _pairs(runs)
    comparison = study.scm.compare(
        {
            name: SimulationResults.from_json(source.read_text(encoding="utf-8"))
            for name, source in sources.items()
        },
        treatment=treatment,
        baseline=None if baseline is None else _number(baseline),
        tolerance=tolerance,
        history=history,
    )
    summary = list(comparison.summaries())
    extra = {"patterns": comparison.patterns.to_dicts()} if patterns else {}
    _write(dest, comparison.html() if suffix == ".html" else comparison.to_json())
    output(
        dict(
            path=dest,
            reference=comparison.reference,
            seeds=len(comparison.seeds),
            tolerance=tolerance,
            summary=summary,
            **extra,
        )
    )
