"""Time optimized gallery builds against the pinned Mesa examples.

The measured Rust interval covers simulate(), including initialization and all
recorded rows. The separate process time includes startup and JSON export.
"""

import argparse
import csv
import gc
import json
import os
import subprocess
from importlib import import_module
from pathlib import Path
from statistics import median
from time import perf_counter

from . import MODELS

# Mesa 4.0.0a3.dev, 4fcfdda. Keep imports optional for ordinary gallery use.
REFERENCE = {
    "virus_on_network": "basic VirusOnNetwork",
    "tram_model": "experimental TransitSystem TramScenario",
    "boltzmann_wealth_model": "basic BoltzmannWealth BoltzmannScenario",
    "conways_game_of_life": "basic ConwaysGameOfLife",
    "schelling": "basic Schelling SchellingScenario",
    "boid_flockers": "basic BoidFlockers BoidsScenario",
    "alliance_formation": "advanced MultiLevelAllianceModel AllianceScenario",
    "wolf_sheep": "advanced WolfSheep WolfSheepScenario",
    "pd_grid": "advanced PdGrid PrisonersDilemmaScenario",
    "sugarscape_g1mt": "advanced SugarscapeG1mt SugarScapeScenario",
    "epstein_civil_violence": "advanced EpsteinCivilViolence EpsteinScenario",
}


def reference(name):
    category, cls, *scenario = REFERENCE[name].split()
    module = import_module(f"mesa.examples.{category}.{name}.model")
    model = getattr(module, cls)
    if scenario:
        config = getattr(module, scenario[0])
        return lambda: model(scenario=config(rng=1))
    return lambda: model(rng=1)


def measure(folder, name, repetitions, baseline):
    directory = folder / name
    binary = directory / ("run.exe" if os.name == "nt" else "run")
    expected = json.loads((directory / "results.json").read_text())
    steps = expected["runs"][0]["round"]
    if json.loads((directory / "plan.json").read_text()) != json.loads(
        MODELS[name]().to_json()
    ):
        raise ValueError(f"{name} must use the default plan")
    if baseline:
        for file in ("plan.json", "results.json"):
            if json.loads((baseline / name / file).read_text()) != json.loads(
                (directory / file).read_text()
            ):
                raise ValueError(f"{name} differs from baseline in {file}")
    new = reference(name)

    def python_run():
        gc.collect()
        t = perf_counter()
        m = new()
        for _ in range(steps):
            m.step()
        elapsed = perf_counter() - t
        if m.time != steps:
            raise ValueError(f"{name} ended at time {m.time}")
        return {"mesa_ms": elapsed * 1000}

    def rust_run():
        t = perf_counter()
        p = subprocess.run(
            [binary, "--require-typed", "--timing"], check=True, capture_output=True
        )
        elapsed = perf_counter() - t
        if json.loads(p.stdout) != expected:
            raise ValueError(f"{name} produced unexpected tables")
        return {"typed_ms": float(p.stderr) * 1000, "process_ms": elapsed * 1000}

    trials = []
    # Discard a warmup and alternate which implementation runs first.
    for i in range(repetitions + 1):
        trial = python_run() | rust_run() if i % 2 else rust_run() | python_run()
        if i:
            trials.append(trial)
    row = {
        "model": name,
        "steps": steps,
        **{k: median(t[k] for t in trials) for k in trials[0]},
    }
    row["speedup_vs_mesa"] = row["mesa_ms"] / row["typed_ms"]
    return row, trials


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("gallery", type=Path)
    parser.add_argument(
        "--baseline",
        type=Path,
        help="Require matching plans and outputs from an older build",
    )
    parser.add_argument("--repetitions", type=int, default=9)
    args = parser.parse_args()
    if args.repetitions < 1:
        parser.error("Expected at least one repetition")
    rows = []
    raw = {}
    for name in MODELS:
        row, raw[name] = measure(args.gallery, name, args.repetitions, args.baseline)
        print(json.dumps(row), flush=True)
        rows.append(row)
    (args.gallery / "samples.json").write_text(json.dumps(raw, indent=2) + "\n")
    with (args.gallery / "timings.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    main()
