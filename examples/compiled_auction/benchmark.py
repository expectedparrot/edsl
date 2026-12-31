"""Benchmark persisted experiment execution through the ep CLI, with parity checks."""

import argparse
import json
import os
import platform
import random
import sqlite3
import subprocess
import sys
from pathlib import Path
from statistics import median
from time import perf_counter


def trace(root):
    with sqlite3.connect(root / "state-0.sqlite") as db:
        rows = [
            json.loads(r[0])
            for r in db.execute("SELECT payload FROM state_events ORDER BY sequence")
        ]
    keys = (
        "kind",
        "scope",
        "target",
        "version",
        "command",
        "inputs",
        "state",
        "value",
        "status",
        "reason_code",
        "outcomes",
    )
    events = [{k: r[k] for k in keys if k in r} for r in rows]
    players = [
        json.loads(line)
        for line in (root / "player-decisions.jsonl").read_text().splitlines()
    ]
    for row in players:
        row["request"].pop("decision_id")
    return {
        "events": events,
        "players": players,
        "responses": json.loads((root / "responses.json").read_text()),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--samples", type=int, default=5)
    parser.add_argument("--iterations", type=int, default=2)
    args = parser.parse_args()
    if args.samples < 3 or args.iterations < 2:
        parser.error("Use at least three samples and two games per sample")
    from edsl.workflows import WorkflowExperiment

    experiment = WorkflowExperiment.load(args.file)
    if any(
        experiment.execution_plan.resolve(a.traits).kind
        not in {"scripted", "state_machine"}
        for a in experiment.agents
    ):
        raise ValueError("Benchmark allows no external inference")
    args.output.mkdir(parents=True, exist_ok=False)
    out = args.output.resolve()
    samples = []
    reference = None
    for sample in range(args.samples + 1):
        modes = ["python", "rust"]
        random.Random(1729 + sample).shuffle(modes)
        for backend in modes:
            directory = out / f"sample-{sample}-{backend}"
            command = [
                sys.executable,
                "-m",
                "edsl",
                "orchestration",
                "run",
                "--file",
                str(args.file.resolve()),
                "--backend",
                backend,
                "--iterations",
                str(args.iterations),
                "--output",
                str(directory),
            ]
            start = perf_counter()
            result = subprocess.run(
                command, capture_output=True, text=True, check=False
            )
            elapsed = perf_counter() - start
            reply = json.loads(result.stdout)
            (out / f"receipt-{sample}-{backend}.json").write_text(
                json.dumps(
                    {
                        "argv": ["ep", *command[3:]],
                        "exit_code": result.returncode,
                        "reply": reply,
                        "stderr": result.stderr,
                    },
                    indent=2,
                )
                + "\n"
            )
            assert result.returncode == 0 and reply["status"] == "ok", reply
            data = reply["data"]["simulation"]
            assert data["status"] == "completed", data
            for run in data["runs"]:
                actual = trace(directory / run["directory"])
                if reference is None:
                    reference = actual
                assert actual == reference, (
                    f"Outcome mismatch: {directory / run['directory']}"
                )
            row = {
                "sample": sample,
                "warmup": sample == 0,
                "backend": backend,
                "cli_seconds": elapsed,
                "preparation_seconds": data["preparation_seconds"],
                "game_seconds": [r["seconds"] for r in data["runs"]],
                "iterations": args.iterations,
            }
            samples.append(row)
            (out / "samples.json").write_text(json.dumps(samples, indent=2) + "\n")
            print(json.dumps(row), flush=True)
    summary = {}
    for backend in ["python", "rust"]:
        rows = [r for r in samples if not r["warmup"] and r["backend"] == backend]
        values = [sum(r["game_seconds"]) / args.iterations for r in rows]
        summary[backend] = {
            "median_game_seconds": median(values),
            "min_game_seconds": min(values),
            "max_game_seconds": max(values),
            "median_cli_seconds_per_game": median(
                r["cli_seconds"] / args.iterations for r in rows
            ),
            "median_preparation_seconds": median(
                r["preparation_seconds"] for r in rows
            ),
        }
    summary["speedup"] = (
        summary["python"]["median_game_seconds"]
        / summary["rust"]["median_game_seconds"]
    )
    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    (out / "parity.json").write_text(
        json.dumps(
            {
                "games": len(samples) * args.iterations,
                "state_events_per_game": len(reference["events"]),
                "player_decisions_per_game": len(reference["players"]),
                "exact_logical_match": True,
                "excluded_identity_fields": ["random workflow IDs", "timestamps"],
            },
            indent=2,
        )
        + "\n"
    )
    (out / "environment.json").write_text(
        json.dumps(
            {
                "python": sys.version,
                "platform": platform.platform(),
                "load_average_end": os.getloadavg(),
                "edsl_commit": subprocess.check_output(
                    ["git", "rev-parse", "HEAD"], text=True
                ).strip(),
            },
            indent=2,
        )
        + "\n"
    )
    print(json.dumps(summary), flush=True)


if __name__ == "__main__":
    main()
