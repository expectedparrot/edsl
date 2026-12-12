"""Compare repeated matched Harbor runs, keeping the case as the sampling unit."""

import argparse
import csv
import hashlib
import json
from pathlib import Path
import random
from statistics import quantiles
import sys

from compare import compare, load


def batches(paths):
    runs = []
    settings0 = None
    for path in paths:
        plan = json.loads((path / "plan.json").read_text())
        settings = plan["container_image_id"], plan["guidance_sha256"]
        if runs and settings != settings0:
            raise ValueError("Image or guidance changed within an arm")
        settings0 = settings
        for name in plan["tasks"]:
            for skill, digest in plan["guidance_sha256"].items():
                file = path / "tasks" / name / "environment" / f"{skill}.md"
                if hashlib.sha256(file.read_bytes()).hexdigest() != digest:
                    raise ValueError(f"Changed guidance in {file}")
        runs.append(load([path]))
    return settings0, runs


def paired(before, after):
    if len(before) != len(after) or len(before) < 2:
        raise ValueError("Supply equal numbers of repeated batches per arm")
    rows = []
    for i, (a, b) in enumerate(zip(before, after), 1):
        if i > 1:
            compare(before[0], a)
        for row in compare(a, b):
            rows.append(dict(round=i, **row))
    return rows


def interval(rows, draws=10000):
    """Bootstrap cases, keeping every trial of a sampled case together."""
    by_case = {}
    for row in rows:
        totals = by_case.setdefault(row["case"], [0, 0])
        totals[0] += row["delta"]
        totals[1] += row["possible"]
    cases = list(by_case.values())
    rng = random.Random(20261212)
    scores = []
    for _ in range(draws):
        sample = rng.choices(cases, k=len(cases))
        delta, possible = map(sum, zip(*sample))
        scores.append(100 * delta / possible)
    cuts = quantiles(scores, n=40, method="inclusive")
    return cuts[0], cuts[-1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before", type=Path, nargs="+", required=True)
    parser.add_argument("--after", type=Path, nargs="+", required=True)
    args = parser.parse_args()
    paths = args.before + args.after
    if len({p.resolve() for p in paths}) != len(paths):
        parser.error("Each batch must be distinct")
    (image, old), before = batches(args.before)
    (other, new), after = batches(args.after)
    if image != other or old == new:
        parser.error("Expected the same image and different skill files")
    rows = paired(before, after)
    writer = csv.DictWriter(sys.stdout, fieldnames=rows[0], lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    low, high = interval(rows)
    delta = 100 * sum(r["delta"] for r in rows) / sum(r["possible"] for r in rows)
    print(
        f"Change {delta:+.2f} pp, 95% case bootstrap [{low:+.2f}, {high:+.2f}]",
        file=sys.stderr,
    )


if __name__ == "__main__":
    main()
