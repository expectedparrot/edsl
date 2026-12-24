"""Run the two plans in Rust and check every row by offline Python replay."""

import argparse
import json
from pathlib import Path

from edsl import Cache, Model
from edsl.sharedstate import Simulation, SimulationResults
from plans import repair, inventory, interpret, dispatch


def run(folder, tag, mode):
    folder.mkdir(parents=True, exist_ok=False)
    model = Model(tag, service_name="ollama", reasoning_effort="none", temperature=0)
    manifest = {"model": tag, "mode": mode, "experiments": {}}
    builders = (interpret, dispatch) if mode == "language" else (repair, inventory)
    for build in builders:
        name = build.__name__
        print(f"Running {name} with {tag}", flush=True)
        plan_file = folder / f"{name}.plan.json"
        experiment = build(model, forecast=True) if mode == "forecast" else build(model)
        plan_file.write_text(experiment.to_json())
        plan = Simulation.from_json(plan_file.read_text())
        cache = Cache()
        result = plan.run(backend="rust", cache=cache)
        results_file = folder / f"{name}.results.json"
        results_file.write_text(result.to_json())
        replay = plan.run(replay=SimulationResults.from_json(results_file.read_text()))
        if replay.rows != result.rows or any(
            r["rejections"] for r in result.rows["runs"]
        ):
            raise ValueError(f"Failed replay or rejected transition in {name}")
        manifest["experiments"][name] = dict(
            runs=plan.run_count,
            decisions=len(result.rows["decisions"]),
            cache_entries=len(cache),
        )
        print(manifest["experiments"][name], flush=True)
        (folder / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--ollama", default="qwen3.5:9b-mlx")
    parser.add_argument(
        "--mode",
        choices=["direct", "forecast", "language"],
        default="direct",
    )
    args = parser.parse_args()
    run(args.output, args.ollama, args.mode)
