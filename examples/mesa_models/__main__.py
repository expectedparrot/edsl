"""Build Mesa examples as standalone Rust executables and collect their output."""

import argparse
import json
import os
import subprocess
import time
from pathlib import Path

from edsl.sharedstate import Simulation, SimulationResults

from . import MODELS


def build(name, directory, options, source):
    directory.mkdir(parents=True, exist_ok=False)
    plan = MODELS[name](**options)
    path = directory / "plan.json"
    path.write_text(plan.to_json(), encoding="utf-8")
    restored = Simulation.from_json(path.read_text(encoding="utf-8"))
    compiler = restored.compile(optimize=True)
    if source:
        compiler.write(directory / "rust")
    binary = compiler.build(directory / ("run.exe" if os.name == "nt" else "run"))
    start = time.perf_counter()
    result = subprocess.run([binary], capture_output=True, text=True)
    seconds = time.perf_counter() - start
    if result.returncode:
        raise RuntimeError(
            f"{name} failed with exit code {result.returncode} {result.stderr}"
        )
    tables = SimulationResults.from_json(result.stdout)
    if len(tables.rows["runs"]) != 1 or any(
        row["rejections"] for row in tables.rows["runs"]
    ):
        raise ValueError(f"{name} had incomplete runs or rejected transitions")
    row = tables.rows["runs"][0]
    if len(tables.rows["rounds"]) != row["round"] + 1:
        raise ValueError(f"{name} has incomplete history")
    (directory / "results.json").write_text(result.stdout, encoding="utf-8")
    return dict(
        model=name,
        typed=compiler.is_typed,
        seed=plan.seed,
        rounds=row["round"],
        stop_reason=row["stop_reason"],
        seconds=round(seconds, 4),
        executable=str(binary),
        plan=str(path),
        results=str(directory / "results.json"),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", choices=["all", *MODELS])
    parser.add_argument(
        "--out", type=Path, required=True, help="Parent directory for new model folders"
    )
    parser.add_argument(
        "--source", action="store_true", help="Keep standalone Cargo projects"
    )
    parser.add_argument(
        "--options",
        type=json.loads,
        default={},
        help="JSON keyword arguments for a single builder",
    )
    parser.add_argument("--seed", type=int)
    parser.add_argument("--rounds", type=int)
    args = parser.parse_args()
    options = args.options
    if not isinstance(options, dict) or args.model == "all" and options:
        parser.error("--options requires a JSON object and a single model")
    for k in ("rounds", "seed"):
        if getattr(args, k) is not None:
            options[k] = getattr(args, k)
    names = list(MODELS) if args.model == "all" else [args.model]
    if any((args.out / name).exists() for name in names):
        parser.error("Choose a new output location. Model folders already exist.")
    for name in names:
        print(
            json.dumps(build(name, args.out / name, options, args.source)), flush=True
        )

    if args.model == "all":
        from .viewer import render

        render(args.out)


if __name__ == "__main__":
    main()
