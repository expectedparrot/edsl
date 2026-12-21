"""Pair complete Harbor vignette batches using task digests and rubric grades."""

import argparse
import csv
import json
from pathlib import Path
import sys


def load(batches):
    rows = {}
    for batch in batches:
        plan = json.loads((batch / "plan.json").read_text())
        for name, digest in plan["tasks"].items():
            if name in rows:
                raise ValueError(f"Duplicate case {name}")
            record = batch / "records" / name
            score = json.loads((record / "score.json").read_text())
            summary = json.loads((record / "summary.json").read_text())
            judge = score["judge"]
            criteria = {c["id"]: c["possible"] for c in score["criteria"]}
            if (
                summary["case"] != name
                or summary["earned"] != score["earned"]
                or len(criteria) != len(score["criteria"])
                or sum(criteria.values()) != score["possible"]
                or sum(c["earned"] for c in score["criteria"]) != score["earned"]
            ):
                raise ValueError(f"Inconsistent grade in {record}")
            rows[name] = dict(
                protocol=(
                    digest,
                    plan["model"],
                    judge["provider"],
                    judge["model"],
                    judge["thinking"],
                    judge["policy"],
                    criteria,
                ),
                earned=score["earned"],
                possible=score["possible"],
                calls=summary["tool_calls"],
                errors=summary["tool_errors"],
                missed=" ".join(
                    sorted(
                        c["id"]
                        for c in score["criteria"]
                        if c["earned"] < c["possible"]
                    )
                ),
            )
    return rows


def compare(before, after):
    if not before or before.keys() != after.keys():
        raise ValueError("Expected matching nonempty case sets")
    pairs = []
    for name, a in sorted(before.items()):
        b = after[name]
        if a["protocol"] != b["protocol"]:
            raise ValueError(f"Task, model, judge or rubric changed for {name}")
        pairs.append(
            dict(
                case=name,
                possible=a["possible"],
                before=a["earned"],
                after=b["earned"],
                delta=b["earned"] - a["earned"],
                calls_before=a["calls"],
                calls_after=b["calls"],
                errors_before=a["errors"],
                errors_after=b["errors"],
                missed_before=a["missed"],
                missed_after=b["missed"],
            )
        )
    return pairs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before", type=Path, nargs="+", required=True)
    parser.add_argument("--after", type=Path, nargs="+", required=True)
    args = parser.parse_args()
    pairs = compare(load(args.before), load(args.after))
    writer = csv.DictWriter(sys.stdout, fieldnames=pairs[0], lineterminator="\n")
    writer.writeheader()
    writer.writerows(pairs)


if __name__ == "__main__":
    main()
