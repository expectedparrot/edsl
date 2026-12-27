"""Time independent, single-threaded trials including randomized setup."""

import argparse
import csv
import hashlib
import json
import math
import random
import statistics
import subprocess
from pathlib import Path

from edsl.sharedstate import Simulation

from . import MODELS


def validate(name, large, row):
    """Check invariants independently of the native timer."""
    if name == "Schelling":
        side, n = (100, 8000) if large else (40, 1000)
        people = row["residents"]
        empty = row["vacancies"]
        if (
            len(people) != n
            or len(empty) != side**2 - n
            or {a["site"] for a in people.values()} | set(empty.values())
            != set(map(str, range(side**2)))
            or any(
                k != a["id"]
                or type(a["happy"]) is not bool
                or a["group"] != 1 + int(int(k) >= n // 2)
                for k, a in people.items()
            )
        ):
            raise ValueError("Invalid resident, occupancy or vacancy")
    elif name == "Flocking":
        side, n = (150, 400) if large else (100, 200)
        birds = row["birds"]
        if len(birds) != n or any(
            a["id"] != int(k)
            or not (0 <= a["x"] < side and 0 <= a["y"] < side)
            or not math.isclose(
                math.hypot(a["dx"], a["dy"]), 1.0, abs_tol=1e-12, rel_tol=0.0
            )
            for k, a in birds.items()
        ):
            raise ValueError("Invalid bird identity, position or velocity")
    else:
        side = 100 if large else 25
        if (
            not (0 <= row["grass"] <= side**2)
            or row["sheep"].keys() & row["wolves"].keys()
        ):
            raise ValueError("Invalid grass count or shared species IDs")
        for kind in ("sheep", "wolves"):
            for k, a in row[kind].items():
                if (
                    int(k) != a["id"]
                    or not (0 <= a["x"] < side and 0 <= a["y"] < side)
                    or int(a["site"]) != a["x"] * side + a["y"]
                    or not math.isfinite(a["energy"])
                    or a["energy"] < 0
                ):
                    raise ValueError("Invalid animal identity, position or energy")


def reference_hashes(folder, seeds):
    samples = json.loads((folder / "samples.json").read_text())
    expected = {s["seed"]: s.get("result_sha256") for s in samples}
    if len(expected) != len(samples) or set(seeds) != expected.keys():
        raise ValueError(f"Reference seed set differs for {folder.name}")
    if not all(expected.values()):
        raise ValueError(
            f"Missing result hashes for {folder.name}. Rerun the reference benchmark."
        )
    return expected


def measure(name, large, seeds, out, protocol, reference=None):
    case = name + ("-large" if large else "-small")
    expected = reference_hashes(reference / case, seeds) if reference else None
    folder = out / case
    folder.mkdir(exist_ok=True, parents=True)
    plan = MODELS[name](large, protocol=protocol)
    encoded = plan.to_json()
    (folder / "plan.json").write_text(encoded)
    compiler = Simulation.from_json(encoded).compile(optimize=True)
    if not compiler.is_typed:
        raise RuntimeError(f"{case} requires typed execution")
    binary = compiler.build()
    samples = []
    for i, seed in enumerate([seeds[0], *seeds]):
        p = subprocess.run(
            [
                binary,
                "--require-typed",
                "--timing",
                "--workers",
                "1",
                "--seed",
                str(seed),
            ],
            check=True,
            capture_output=True,
        )
        result = json.loads(p.stdout)
        (row,) = result["runs"]
        if (
            row["round"] != plan.max_rounds
            or row["rejections"]
            or row["seed"] != seed
            or result["rounds"]
            or result["events"]
        ):
            raise ValueError(f"Incomplete run for {case}, seed {seed}")
        validate(name, large, row)
        if i == 0:
            warmup = p.stdout
            continue
        digest = hashlib.sha256(p.stdout).hexdigest()
        if expected is not None and expected[seed] != digest:
            raise ValueError(
                f"Result mismatch for {case}, seed {seed}. Check the random protocol and plan."
            )
        if i == 1:
            if warmup != p.stdout:
                raise ValueError("Same seed did not reproduce the warmup")
            (folder / "result.json").write_bytes(p.stdout)
        samples.append(dict(seed=seed, ms=float(p.stderr) * 1000, result_sha256=digest))
    (folder / "samples.json").write_text(json.dumps(samples, indent=2) + "\n")
    return dict(
        case=case,
        trials=len(seeds),
        steps=plan.max_rounds,
        ms=statistics.median(s["ms"] for s in samples),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("artifacts/abm_comparison"))
    parser.add_argument("--runs", type=int, default=100)
    parser.add_argument(
        "--protocol", choices=["sha256", "splitmix64"], default="sha256"
    )
    parser.add_argument(
        "--verify-against",
        type=Path,
        metavar="DIR",
        help="Require the same seeds and byte-identical final results as a saved run.",
    )
    args = parser.parse_args()
    if args.verify_against and args.out.resolve() == args.verify_against.resolve():
        parser.error("Choose a separate output directory to preserve the reference run")
    if not 1 <= args.runs <= 10000:
        parser.error("Choose 1 to 10000 trials")
    seeds = random.Random(42).sample(range(1, 10001), args.runs)
    rows = []
    for name in MODELS:
        for large in (False, True):
            row = measure(
                name, large, seeds, args.out, args.protocol, args.verify_against
            )
            rows.append(row)
            print(json.dumps(row), flush=True)
    with (args.out / "medians.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    main()
