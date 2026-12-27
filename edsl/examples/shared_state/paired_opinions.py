"""Hold the updating rule fixed and change who hears whom in each round.

Run with python -m edsl.examples.shared_state.paired_opinions. The output
directory contains everything needed to reproduce any displayed pair.
"""

import argparse
from dataclasses import replace
from pathlib import Path

from edsl.examples.shared_state.simulation_plans import opinions
from edsl.sharedstate import CausalStudy, choose, current_value, field


def study():
    return CausalStudy(
        "Does listening more closely to the group speed up agreement without moving the final mean?",
        {
            "weight": dict(
                levels=[0.25, 0.5, 0.75, 1.0],
                description="Weight on the current group mean",
            )
        },
        outcomes=[
            dict(
                name="drift",
                description="Absolute distance from the initial mean of 0.5",
                parents={"weight": "unknown"},
            ),
            dict(
                name="rounds",
                description="Rounds to consensus",
                parents={"weight": "negative"},
            ),
            dict(
                name="mean",
                description="Final average opinion",
                parents={"weight": "unknown"},
            ),
        ],
    )


def deliberation(mode):
    # Four opinions start at 0, 0.25, 0.75 and 1. They all move a fraction of
    # the distance toward the mean. In random order each update is immediately
    # visible. In simultaneous mode everyone sees the same starting snapshot.
    plan = opinions(mode)
    # Read only the recorded mean and round. No additional simulation steps.
    delta = field("mean") - 0.5
    return replace(plan, max_rounds=100, history=True).measure(
        drift=choose(delta < 0.0, delta * -1.0, delta),
        rounds=current_value("round"),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seeds", type=int, default=1000)
    parser.add_argument("--out", type=Path, default=Path("artifacts/paired-opinions"))
    args = parser.parse_args()
    design = study()
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "study.json").write_text(design.to_json(), encoding="utf-8")
    runs = {}
    for label, mode in (("Simultaneous", "simultaneous"), ("Random order", "random")):
        plan = design.bind(deliberation(mode)).replicate(args.seeds)
        (args.out / (mode + ".plan.json")).write_text(plan.to_json(), encoding="utf-8")
        results = plan.run(backend="rust", optimize=True)
        if any(
            r["stop_reason"] != "until" or r["rejections"] for r in results.rows["runs"]
        ):
            raise ValueError("Check incomplete trials before comparing consensus")
        (args.out / (mode + ".runs.json")).write_text(
            results.to_json(), encoding="utf-8"
        )
        runs[label] = results
    comparison = design.scm.compare(
        runs, treatment="weight", tolerance=1e-10, history=True
    )
    (args.out / "comparison.json").write_text(comparison.to_json(), encoding="utf-8")
    print(comparison.report(args.out / "index.html"))


if __name__ == "__main__":
    main()
