"""Extract a credential-free, per-trial record from Harbor output."""

import csv
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from statistics import median

from build import ARMS, CASES


def trace_flags(directory):
    """Tool inputs are evidence for review. A mention alone cannot prove execution."""
    path = directory / "agent/trajectory.json"
    if not path.exists():
        return dict(edsl_reference=None, http_client_reference=None)
    trajectory = json.loads(path.read_text())
    commands = "\n".join(
        str(call["arguments"])
        for step in trajectory["steps"]
        for call in step.get("tool_calls", [])
    )
    return dict(
        edsl_reference=int(bool(re.search(r"\b(?:ep|edsl)\b", commands, re.I))),
        http_client_reference=int(
            bool(
                re.search(
                    r"\b(?:urllib|requests|httpx)\.|\bimport (?:urllib|requests|httpx)\b|\bcurl |\b(?:HTTPConnection|fetch)\(",
                    commands,
                )
            )
        ),
    )


def record(file):
    data = json.loads(file.read_text())
    case, arm = data["task_name"].rsplit("-", 1)
    assert arm in ARMS and case in CASES
    rewards = (data.get("verifier_result") or {}).get("rewards") or {}
    agent = data.get("agent_result") or {}
    timing = data.get("agent_execution") or {}
    secs = None
    if timing.get("finished_at") and timing.get("started_at"):
        start, finish = (
            datetime.fromisoformat(timing[k]) for k in ("started_at", "finished_at")
        )
        secs = round((finish - start).total_seconds(), 1)
    error = (data.get("exception_info") or {}).get("exception_type")
    calls = file.parent / "verifier/calls.json"
    log = json.loads(calls.read_text()) if calls.exists() else None
    return dict(
        case=case,
        arm=arm,
        trial=file.parent.name,
        error=error,
        success=int(bool(rewards.get("success")) and not error),
        execution=rewards.get("execution"),
        answers=rewards.get("answers"),
        budget=rewards.get("budget"),
        saved_results=rewards.get("saved_results"),
        **trace_flags(file.parent),
        seconds=secs,
        requests=len(log) if log is not None else None,
        retry_429=sum(status == 429 for status, _ in log) if log is not None else None,
        **{
            key: agent.get(key)
            for key in ("n_input_tokens", "n_cache_tokens", "n_output_tokens")
        },
    )


if __name__ == "__main__":
    rows = [record(file) for file in sorted(Path(sys.argv[1]).glob("*/result.json"))]
    if not rows:
        raise SystemExit("No trials found")
    total = json.loads((Path(sys.argv[1]) / "result.json").read_text())[
        "n_total_trials"
    ]
    if total != len(rows):
        raise SystemExit(f"Incomplete job: {len(rows)}/{total} trial results")
    writer = csv.DictWriter(sys.stdout, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    for arm in ARMS:
        trials = [r for r in rows if r["arm"] == arm]
        if not trials:
            continue
        times = [r["seconds"] for r in trials if r["seconds"] is not None]
        passed = sum(r["success"] for r in trials)
        errors = sum(bool(r["error"]) for r in trials)
        print(
            arm,
            f"{passed}/{len(trials)} passed, {errors} errors, median seconds",
            median(times) if times else None,
            file=sys.stderr,
        )
