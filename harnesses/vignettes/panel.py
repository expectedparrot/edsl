"""Summarize matched Harbor batches, allowing different candidate harnesses and models."""

import argparse
from collections import Counter
import csv
import json
from pathlib import Path
import sys

import compare
import report


def read(path):
    return json.loads(path.read_text())


def summarize(paths):
    trials = set()
    repeats = Counter()
    reference = None
    rows = []
    for batch in paths:
        plan = read(batch / "plan.json")
        graded = compare.load([batch])
        # Exclude only the candidate model from the matched protocol.
        protocol = {
            case: (item["protocol"][0], *item["protocol"][2:])
            for case, item in graded.items()
        }
        settings = (
            protocol,
            plan["container_image_id"],
            plan["source_sha256"],
            plan.get("guidance_sha256"),
        )
        if reference is None:
            reference = settings
        if reference != settings:
            raise ValueError(
                f"Different inputs, image, guidance or grading protocol in {batch}"
            )
        harness = plan["candidate"]
        model = plan["model"]
        provider = plan["candidate_provider"]
        key = harness, provider, model
        repeats[key] += 1
        for name, item in sorted(graded.items()):
            folder = batch / "records" / name
            meta = read(folder / "run.json")
            if (meta["harness"], meta["provider"], meta["model"]) != key or meta[
                "observed_models"
            ] != [[provider, model]]:
                raise ValueError(f"Unexpected candidate for {folder}")
            if meta["trial"] in trials:
                raise ValueError(f"Repeated trial {meta['trial']}")
            trials.add(meta["trial"])
            trajectory = read(
                batch / "jobs/vignettes" / meta["trial"] / "agent/trajectory.json"
            )
            metrics = trajectory["final_metrics"]
            if harness == "opencode" and meta["user_turns"] > 1:
                # The final native trajectory covers only the last turn.
                tokens = meta["tokens"]
                metrics = dict(
                    total_prompt_tokens=tokens["input"] + tokens["cacheRead"],
                    total_completion_tokens=tokens["output"],
                    total_cached_tokens=tokens["cacheRead"],
                )
            rows.append(
                dict(
                    harness=harness,
                    model=model,
                    version=trajectory["agent"]["version"],
                    round=repeats[key],
                    case=name,
                    earned=item["earned"],
                    possible=item["possible"],
                    router_first=report.router_first(folder),
                    calls=item["calls"],
                    errors=item["errors"],
                    seconds=round(meta["duration_seconds"], 2),
                    prompt_tokens=metrics["total_prompt_tokens"],
                    completion_tokens=metrics["total_completion_tokens"],
                    cached_tokens=metrics.get("total_cached_tokens") or 0,
                    missed=item["missed"],
                )
            )
    if not rows or len(set(repeats.values())) != 1:
        raise ValueError("Expected complete, equally repeated batches")
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batches", type=Path, nargs="+")
    rows = summarize(parser.parse_args().batches)
    writer = csv.DictWriter(sys.stdout, fieldnames=rows[0], lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
