"""CLI for paired institutional experiments."""

import argparse
import json
import subprocess
from pathlib import Path

from .design import DESIGNS
from .review import render
from .runner import replay, run


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True, dest="command")
    start = commands.add_parser("run", help="Generate and run matched pairs")
    start.add_argument("--task", choices=[*DESIGNS, "all"], default="committee")
    start.add_argument("--pairs", type=int, default=1)
    start.add_argument(
        "--workers", type=int, default=1, help="Maximum concurrent independent pairs"
    )
    start.add_argument("--seed", type=int, default=42)
    start.add_argument(
        "--driver", choices=["baseline", "claude", "codex"], default="baseline"
    )
    start.add_argument("--model")
    start.add_argument("--out", type=Path, required=True)
    check = commands.add_parser("replay", help="Verify saved runs without model calls")
    check.add_argument("folder", type=Path)
    review = commands.add_parser("review", help="Render an offline operator dashboard")
    review.add_argument("folder", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "replay":
            report = replay(args.folder)
        elif args.command == "review":
            report = {"html": str(render(args.folder))}
        else:
            tasks = list(DESIGNS) if args.task == "all" else [args.task]
            summary = run(
                args.out,
                tasks,
                args.pairs,
                args.seed,
                args.driver,
                args.model,
                args.workers,
            )
            report = dict(
                driver=args.driver,
                pairs_per_task=args.pairs,
                path=str(args.out),
                html=str(render(args.out)),
                endpoints={
                    task: {data["primary"]: data["metrics"][data["primary"]]}
                    for task, data in summary.items()
                },
            )
    except (ValueError, OSError, KeyError, subprocess.SubprocessError) as e:
        parser.error(str(e))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
