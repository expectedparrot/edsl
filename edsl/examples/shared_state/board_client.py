"""Participant interface to an existing local research board."""

import argparse
import json
from pathlib import Path
import re
import sys

from .research_board import Forum


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--room", required=True, type=Path)
    parser.add_argument("--agent", required=True)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--title")
    action.add_argument("--reply", type=int)
    args = parser.parse_args()
    if not re.fullmatch(r"Agent[1-9][0-9]*", args.agent):
        parser.error("Use Agent1, Agent2, etc.")
    db = args.room / "board.sqlite3"
    if not db.is_file():
        parser.error("Unknown board")
    rules = json.loads((args.room / "settings.json").read_text(encoding="utf-8"))
    forum = Forum(db, **rules)
    if args.title is None and args.reply is None:
        print(json.dumps(forum.read(args.agent), ensure_ascii=False, indent=2))
        return

    try:
        version = forum.post(
            args.agent,
            sys.stdin.read(),
            title=args.title or "",
            reply_to=f"Post {args.reply}" if args.reply is not None else "",
        )
    except ValueError as exc:
        print(json.dumps({"status": "rejected", "reason": str(exc)}))
        raise SystemExit(5) from exc
    print(json.dumps({"status": "applied", "version": version}))


if __name__ == "__main__":
    main()
