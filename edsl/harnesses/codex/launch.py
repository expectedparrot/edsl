"""Launch Codex with a workspace-bound native EDSL survey tool, without editing global config."""

import argparse
import json
import os
from pathlib import Path
import sys
import uuid


def command(ep, root, workspace, session_id, codex="codex", python=sys.executable):
    source = Path(__file__).parent
    args = [
        str(source / "server.py"),
        "--ep",
        str(Path(ep).absolute()),
        "--state-root",
        str(Path(root).resolve()),
        "--workspace",
        str(Path(workspace).resolve()),
        "--session",
        session_id,
    ]
    return [
        codex,
        "--no-daemon",
        "-C",
        str(Path(workspace).resolve()),
        "-c",
        "mcp_servers.edsl_user_input.command=" + json.dumps(python),
        "-c",
        "mcp_servers.edsl_user_input.args=" + json.dumps(args),
        "-c",
        "mcp_servers.edsl_user_input.tool_timeout_sec=86400",
        "-c",
        "mcp_servers.edsl_user_input.required=true",
    ]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--ep", required=True)
    parser.add_argument(
        "--state-root",
        default=str(
            Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state"))
            / "edsl/codex"
        ),
    )
    parser.add_argument("--workspace", default=os.getcwd())
    parser.add_argument(
        "--session",
        default=None,
        help="Reuse this EDSL session ID to resume a paused survey.",
    )
    parser.add_argument("--codex", default="codex")
    parser.add_argument("codex_args", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    session = args.session or str(uuid.uuid4())
    print(f"EDSL survey session: {session}", file=sys.stderr)
    tail = args.codex_args
    if tail[:1] == ["--"]:
        tail = tail[1:]
    cmd = command(args.ep, args.state_root, args.workspace, session, args.codex) + tail
    os.environ["PATH"] = (
        str(Path(args.ep).absolute().parent) + os.pathsep + os.environ.get("PATH", "")
    )
    os.execvp(cmd[0], cmd)


if __name__ == "__main__":
    main()
