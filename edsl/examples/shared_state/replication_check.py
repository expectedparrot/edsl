"""Cross-check native EDSL against four archived AISS experiments, offline.

Pass the directory containing saved paper-study runs. No AISS import, model
credentials or network access are needed. Only aggregate comparisons are saved.
"""

import argparse
import csv
import json
from math import isclose
from pathlib import Path

from edsl.sharedstate import Hypothesis

STUDIES = {
    "Mug bargaining": "mug-original-replication",
    "Job interview": "paper-replications/interview",
    "Bail hearing": "paper-replications-v3/bail",
    "Art auction": "paper-replications-v8/auction",
}


def refit(directory):
    plan = json.loads((directory / "analysis_plan.json").read_text())
    archive = json.loads((directory / "results.json").read_text())
    graph = plan["scm"]
    (equation,) = graph["equations"]
    if (
        equation["family"] not in ("linear", "linear_probability")
        or not equation["include_intercept"]
        or equation["interactions"]
        or plan["estimator"]["covariance"] != "HC3"
        or plan["estimator"]["standardize"]
    ):
        raise ValueError("Expected the paper's unstandardized additive equations")
    causes = {v["name"]: v for v in graph["variables"] if v["kind"] == "exogenous"}
    # Preserve explicit level order. The interview's treatment enumeration
    # is reversed relative to its 0/1 coding.
    scores = {
        name: {v: i for i, v in enumerate(spec["levels"])}
        for name, spec in causes.items()
        if spec["dtype"] in ("ordinal", "binary")
    }
    y = equation["outcome"]
    h = Hypothesis(
        graph["metadata"].get("scenario", graph["name"]),
        vary={x: causes[x]["treatments"] for x in equation["parents"]},
        measure=[y],
        scores=scores,
    )
    with (directory / "observations.csv").open(newline="") as stream:
        rows = [
            {k: r[k] if k in scores else float(r[k]) for k in (*h.vary, y)}
            for r in csv.DictReader(stream)
        ]
    cells = {tuple(row[k] for k in h.vary) for row in rows}
    if len(cells) != len(rows) or len(rows) != archive["design"]["expected"]:
        raise ValueError("Missing or repeated cells")
    fit = h.scm().fit(rows)
    (reference,) = archive["fit"]["equations"]
    for key in ("coefficients", "standard_errors"):
        for term, value in reference[key].items():
            if not isclose(
                value, fit.equations[y][key][term], rel_tol=1e-8, abs_tol=1e-9
            ):
                raise ValueError(f"Mismatch in {directory.name} for {key} of {term}")
    return dict(
        model=archive["model"]["name"],
        fit=fit.to_dict(),
        paper=archive["paper_benchmark"]["coefficients"],
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", type=Path)
    parser.add_argument(
        "--output", type=Path, default=Path("artifacts/auction-scm/archive.json")
    )
    args = parser.parse_args()
    checks = {k: refit(args.runs / v) for k, v in STUDIES.items()}
    args.output.parent.mkdir(exist_ok=True, parents=True)
    args.output.write_text(json.dumps(checks, indent=2))
    print({name: check["fit"]["n"] for name, check in checks.items()})
