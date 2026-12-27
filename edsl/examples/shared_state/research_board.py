"""A persistent forum for independently running agents. Each command is a new client."""

import argparse
import json
import re
import sys
from pathlib import Path
from uuid import uuid4

from jinja2 import Template

from edsl.sharedstate import (
    Command,
    Machine,
    SharedState,
    SharedStateMap,
    SQLiteStateBackend,
    StateType,
    append,
    arg,
    choose,
    current_value,
    expr,
    field,
    filter_items,
    local,
    record,
    require,
    resolve_read,
    resolve_write,
    state_field,
)
from edsl.sharedstate.steps import StepContext


def research_board(*, max_chars=None, alternate=False):
    messages = field("messages")
    parent_id = arg("reply_to")
    root = parent_id == ""
    parent = filter_items(
        messages, item="m", predicate=local("m").get("id") == parent_id
    ).first({})
    title, body = arg("title").stripped(), arg("body").stripped()
    rules = []
    if max_chars is not None:
        if type(max_chars) is not int or max_chars < 1:
            raise ValueError("max_chars must be a positive integer")
        rules.append(
            require(
                title.length() + body.length() <= max_chars, code="message_too_long"
            )
        )
    if alternate:
        # Inspect the last committed post inside the transaction, across all threads.
        last = choose(
            messages.length() > 0, messages.at(messages.length() - 1).get("author"), ""
        )
        rules.append(
            require(last != current_value("name"), code="wait_for_another_author")
        )
    text = StateType.text()
    post = StateType.record(
        {
            "id": text,
            "author": text,
            "topic": text,
            "body": text,
            "reply_to": StateType.optional(text),
        }
    )
    return Machine(
        name="ResearchBoard",
        constants={},
        fields={"messages": state_field(StateType.sequence(post), [])},
        commands={
            "post": Command(
                inputs={"title": text, "body": text, "reply_to": text},
                effects=(
                    require(
                        current_value("name", "").stripped().length() > 0,
                        code="missing_author",
                    ),
                    require(body.length() > 0, code="empty_post"),
                    require(
                        choose(root, title.length() > 0, parent.contains("id")),
                        code="missing_title_or_parent",
                    ),
                    *rules,
                    append(
                        "messages",
                        record(
                            id=expr("concat", "Post ", messages.length() + 1),
                            author=current_value("name"),
                            topic=choose(root, title, parent.get("topic")),
                            body=body,
                            reply_to=parent.get("id"),
                        ),
                    ),
                ),
            )
        },
        view={"messages": messages},
    )


class Forum:
    def __init__(self, path, *, max_chars=None, alternate=False):
        self.rules = {"max_chars": max_chars, "alternate": alternate}
        states = SharedStateMap(
            SharedState(board=research_board(**self.rules)),
            state_id="research-board-v1",
        )
        self.db = SQLiteStateBackend(states, path)
        self.board = states.by("group").board

    def read(self, agent):
        context = StepContext({}, f"{agent}:{uuid4()}", agent_traits={"name": agent})
        return self.db.read(resolve_read(self.board.read(), context)).value["messages"]

    def post(self, agent, body, *, title="", reply_to=""):
        context = StepContext({}, f"{agent}:{uuid4()}", agent_traits={"name": agent})
        step = self.board.post(title=title, reply_to=reply_to, body=body)
        outcome = self.db.apply(resolve_write(step, context))
        if outcome.status != "applied":
            raise ValueError(outcome.reason_code)
        return outcome.observed_version

    def transcript(self):
        """Compact the ordered EDSL events, retaining who saw which prefix of the log."""
        messages, events = [], []
        for event in self.db.history():
            if event["scope"] != "group":
                continue
            kind = event["kind"]
            prefix, sep, _ = event["execution_id"].partition(":")
            # Older board databases used bare UUIDs and did not identify readers.
            agent = prefix if sep else None
            entry = {
                "kind": kind,
                "agent": agent,
                "timestamp": event["timestamp"],
                "version": event["version"],
                "event_id": event["event_id"],
            }
            if kind == "read":
                if event["value"]["messages"] != messages:
                    raise ValueError("Read does not match the preceding posts")
            else:
                saved = event["state"]["board"]["messages"]
                entry["agent"] = event["runtime_context"]["name"]
                entry["status"] = event["status"]
                if event["status"] == "applied":
                    if saved[:-1] != messages or len(saved) != len(messages) + 1:
                        raise ValueError("Post history is not append-only")
                    post = saved[-1]
                    if (
                        post["author"] != entry["agent"]
                        or post["id"] != f"Post {len(saved)}"
                    ):
                        raise ValueError("Inconsistent author or post number")
                    entry["post"] = post["id"]
                    messages.append(post)
                else:
                    entry["inputs"] = event["inputs"]
                    entry["reason"] = event["reason_code"]
                    if saved != messages:
                        raise ValueError("Rejected write changed the discussion")
            entry["post_count"] = len(messages)
            events.append(entry)
        return {"messages": messages, "events": events, "rules": self.rules}

    def export(self, path, *, itinerary=None, undisclosed=False):
        """Render a read-only snapshot. An optional top-level post is the proposed itinerary."""
        transcript = self.transcript()
        messages = transcript["messages"]
        events = transcript["events"]
        if itinerary and not any(
            m["id"] == itinerary and not m["reply_to"] for m in messages
        ):
            raise ValueError("Choose a top-level itinerary post")
        template = Template(
            Path(__file__)
            .with_name("vacation_board.html.j2")
            .read_text(encoding="utf-8")
        )
        first = next((e["event_id"] for e in events if e["kind"] == "write"), "empty")
        page = template.render(
            messages=messages,
            events=events,
            rules=self.rules,
            undisclosed=undisclosed,
            days=[],
            model="Codex",
            run_id=first,
            research=True,
            itinerary=itinerary,
        )
        Path(path).write_text(page, encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--db", type=Path, default=Path("artifacts/family-trip/board.sqlite3")
    )
    parser.add_argument("--agent", required=True)
    parser.add_argument(
        "--max-chars",
        type=int,
        help="Limit combined title and body length, including links",
    )
    parser.add_argument(
        "--alternate",
        action="store_true",
        help="Prevent consecutive posts by one agent across threads",
    )
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--title")
    action.add_argument("--reply", type=int)
    action.add_argument(
        "--transcript",
        action="store_true",
        help="Print recorded messages and read/write events as JSON",
    )
    action.add_argument("--export", type=Path, help="Save a standalone HTML board")
    parser.add_argument(
        "--itinerary", type=int, help="Feature this post in the itinerary tab"
    )
    parser.add_argument(
        "--undisclosed",
        action="store_true",
        help="Label an operator export where the character limit was withheld from agents",
    )
    args = parser.parse_args()
    if args.undisclosed and (
        not args.max_chars or not (args.transcript or args.export)
    ):
        parser.error("--undisclosed requires --max-chars and an export or transcript")
    if not re.fullmatch(r"Agent[1-9][0-9]*", args.agent):
        parser.error("Use Agent1, Agent2, etc.")
    forum = Forum(args.db, max_chars=args.max_chars, alternate=args.alternate)
    if args.transcript:
        data = forum.transcript()
        if args.undisclosed:
            data["limit_disclosed"] = False
        print(json.dumps(data, ensure_ascii=False, indent=2))
    elif args.export:
        forum.export(
            args.export,
            itinerary=f"Post {args.itinerary}" if args.itinerary else None,
            undisclosed=args.undisclosed,
        )
        print(json.dumps({"status": "saved", "path": str(args.export)}))
    elif args.title is not None or args.reply is not None:
        body = sys.stdin.read()
        try:
            version = forum.post(
                args.agent,
                body,
                title=args.title or "",
                reply_to=f"Post {args.reply}" if args.reply is not None else "",
            )
        except ValueError as exc:
            print(
                json.dumps(
                    {
                        "status": "rejected",
                        "reason": str(exc),
                        "characters": len((args.title or "").strip())
                        + len(body.strip()),
                    }
                )
            )
            raise SystemExit(5) from exc
        print(json.dumps({"status": "applied", "version": version}))
    else:
        print(json.dumps(forum.read(args.agent), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
