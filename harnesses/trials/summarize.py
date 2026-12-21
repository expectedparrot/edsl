"""Measure CLI discovery and time to the first successful task command."""

import argparse
from datetime import datetime
import json
from pathlib import Path
import shlex


def summarize(records, task_commands, session_start=None):
    # Parallel CLI calls can finish and append their records out of order.
    ordered = sorted(records, key=lambda row: datetime.fromisoformat(row["started_at"]))
    summary = {
        "cli_calls": len(ordered),
        "failed_calls": 0,
        "discovery_calls": 0,
        "calls_before_task": None,
        "seconds_to_task": None,
        "time_origin": "session_start" if session_start is not None else "first_cli_call",
    }
    for index, row in enumerate(ordered):
        args = row["argv"][1:]
        help_call = "--help" in args or "-h" in args
        failed = row["exit_code"] != 0 or row.get("status") == "error"
        summary["failed_calls"] += int(failed)
        summary["discovery_calls"] += int(help_call or args[:1] in (["skills"], ["info"], ["schema"]))
        if failed or help_call or summary["calls_before_task"] is not None:
            continue
        if any(args[:len(command)] == command for command in task_commands):
            started = datetime.fromisoformat(row["started_at"])
            origin = session_start or datetime.fromisoformat(ordered[0]["started_at"])
            summary["calls_before_task"] = index
            summary["seconds_to_task"] = round((started - origin).total_seconds(), 3)
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log", type=Path, help="Path to commands.jsonl")
    parser.add_argument("--task-command", required=True, action="append",
                        help="Command words after ep, e.g. 'agents create'. Repeat for alternative paths.")
    parser.add_argument("--session-start", type=datetime.fromisoformat,
                        help="Session launch timestamp in ISO 8601 with timezone. Defaults to the first CLI call.")
    args = parser.parse_args()
    commands = [shlex.split(value) for value in args.task_command]
    if not all(commands):
        parser.error("--task-command must contain a command")
    if args.session_start is not None and args.session_start.tzinfo is None:
        parser.error("--session-start needs a timezone")
    with args.log.open(encoding="utf-8") as log:
        print(json.dumps(summarize([json.loads(line) for line in log], commands, args.session_start)))
