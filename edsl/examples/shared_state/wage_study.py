"""One hypothesis, two experiments. Use --propose to draft, then --run to execute."""

import argparse
from dataclasses import replace
from pathlib import Path

from edsl import Model
from edsl.sharedstate import CausalStudy, Simulation, SimulationResults


CLAIM = (
    "A worker privately knows the hourly pay of their fallback job. "
    "A higher fallback wage raises the wage they ask for. "
    "Then an employer sees the request and the hourly dollar value of the worker's output, "
    "but never the fallback wage. A higher wage request reduces the employer's likelihood "
    "of hiring, and higher output value increases it."
)


def experiments(study):
    # These checks document the human review of this particular generated design.
    # If another model uses different names, inspect its design before adapting.
    study.check_visibility(
        wage_request=["fallback_wage"],
        hire_decision=["wage_request", "output_value"],
    )
    # Cutting the incoming edges to wage_request lets us vary it independently.
    # The employer's prompt and information set are identical in both conditions.
    assigned = study.intervene("wage_request")
    assigned.check_visibility(hire_decision=["wage_request", "output_value"])
    return {"chosen": study, "assigned": assigned}


def sensitivity(study):
    """A follow-up 2 x 2 prompt check, motivated by the pilot.

    The original study is the fourth cell. Keep all treatments, numeric
    choices and employer instructions fixed across the four specifications.
    """
    worker, employer = study.decisions
    payoffs = (
        " If hired, you must work at your requested wage instead of the fallback job. "
        "If rejected, you work at the fallback wage. Both jobs are otherwise identical. "
        "Your goal is to maximize your expected hourly pay."
    )
    neutral = {f"Request ${v} per hour": v for v in worker["options"].values()}
    for name, clarify, relabel in [
        ("payoffs", True, False),
        ("neutral", False, True),
        ("both", True, True),
    ]:
        revision = dict(worker)
        if clarify:
            revision["question"] += payoffs
        if relabel:
            revision["options"] = neutral
        yield name, replace(study, decisions=[revision, employer])


def run(root, name, study, model):
    folder = root / name
    folder.mkdir(parents=True, exist_ok=True)
    plan = study.design(model)
    (folder / "study.json").write_text(study.to_json())
    (folder / "graph.dot").write_text(study.scm.to_dot())
    (folder / "plan.json").write_text(plan.to_json())
    print(name, plan.run_count, "cells", study.decision_count, "decisions", flush=True)
    results = plan.run(backend="rust")
    (folder / "results.json").write_text(results.to_json())
    verify(folder)


def verify(folder):
    """Replay in Python from the Rust trace. This makes no inference calls."""
    plan = Simulation.from_json((folder / "plan.json").read_text())
    results = SimulationResults.from_json((folder / "results.json").read_text())
    if plan.run(replay=results).rows != results.rows:
        raise ValueError("Replay mismatch")
    study = CausalStudy.from_json((folder / "study.json").read_text())
    fit = study.scm.fit(results, allow_partial=True)
    if fit.issues:
        print(fit.issues)
    (folder / "fit.json").write_text(fit.to_json())
    print(folder.name, fit.effects.to_dicts())
    # In the original experiment the total effect of the outside option on
    # hiring can also be measured directly, leaving the mediator out.
    if folder.name == "chosen":
        reduced = study.scm.hypothesis.scm().fit(results)
        (folder / "total.json").write_text(reduced.to_json())
        print("Total effects", reduced.effects.to_dicts())


def report(root):
    """Build an offline comparison from the five saved experiments."""
    from jinja2 import Template
    from statistics import mean
    from edsl.sharedstate import FittedSCM

    labels = {
        "chosen": "Original",
        "neutral": "Dollar labels",
        "payoffs": "Explicit payoffs",
        "both": "Both edits",
        "assigned": "Assigned wage",
    }
    variants = {}
    results = []
    for name, label in labels.items():
        folder = root / name
        plan = Simulation.from_json((folder / "plan.json").read_text())
        fit = FittedSCM.from_json((folder / "fit.json").read_text())
        observed = SimulationResults.from_json((folder / "results.json").read_text())
        if fit.scm.fit(observed, allow_partial=True) != fit:
            raise ValueError(f"Stale fitted equations in {folder}")
        results.append(observed)
        runs = observed.rows["runs"]
        outside = fit.scm.hypothesis.vary.get("fallback_wage", ())
        wages = [
            mean(r["wage_request"] for r in runs if r["param.fallback_wage"] == v)
            for v in outside
        ]
        questions = {
            s.job["question"]["question_name"]: s.job["question"]["question_text"]
            for s in plan.schedule
        }
        variants[name] = dict(
            label=label,
            runs=runs,
            questions=questions,
            wages=wages,
            hires=sum(r["hire_decision"] for r in runs),
            eq=fit.equations,
            below=sum(r["wage_request"] < r["param.fallback_wage"] for r in runs)
            if outside
            else None,
        )
    support = results[0].decision_support(*results[1:]).to_dicts()
    employers = [r for r in support if r["machine"] == "employer"]
    baseline = CausalStudy.from_json((root / "chosen/study.json").read_text())
    assigned = CausalStudy.from_json((root / "assigned/study.json").read_text())
    here = Path(__file__)
    template = Template(here.with_suffix(".html.j2").read_text(), autoescape=True)
    page = template.render(
        variants=variants,
        levels=baseline.treatments["fallback_wage"]["levels"],
        values=assigned.treatments["output_value"]["levels"],
        prices=assigned.treatments["wage_request"]["levels"],
        study=baseline.to_json(),
        claim=baseline.text,
        source=here.read_text(),
        model=support[0]["model"],
        support=support,
        employers=employers,
        repeats=sum(r["distinct_answers"] > 1 for r in employers),
        total=sum(len(r.rows["decisions"]) for r in results),
    )
    (root / "index.html").write_text(page)
    print(root / "index.html")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("artifacts/wage-study"))
    parser.add_argument("--ollama", default="qwen3.5:9b-mlx")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--propose", action="store_true")
    mode.add_argument("--run", action="store_true")
    mode.add_argument("--replay", action="store_true")
    mode.add_argument("--report", action="store_true")
    mode.add_argument("--sensitivity", action="store_true")
    args = parser.parse_args()
    root = args.output
    root.mkdir(parents=True, exist_ok=True)
    if args.report:
        return report(root)
    if args.replay:
        for name in ("chosen", "assigned", "payoffs", "neutral", "both"):
            if (
                name in ("chosen", "assigned")
                or (root / name / "results.json").exists()
            ):
                verify(root / name)
        return
    model = Model(
        args.ollama, service_name="ollama", temperature=0, reasoning_effort="none"
    )
    path = root / "study.json"
    if args.propose:
        study = CausalStudy.propose(CLAIM, model=model)
        path.write_text(study.to_json())
        print(path, study.scm.to_dot(), study.decisions, sep="\n")
        print(study.run_count, "cells", study.decision_count, "participant decisions")
        return
    study = CausalStudy.from_json(path.read_text())
    jobs = experiments(study).items()
    if args.sensitivity:
        jobs = sensitivity(study)
    for name, design in jobs:
        run(root, name, design, model)


if __name__ == "__main__":
    main()
