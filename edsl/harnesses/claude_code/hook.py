"""Session environment and fail-closed guard for the Claude terminal adapter."""
import argparse
import json
import os
from pathlib import Path
import shlex
import sys

from adapter import read, save, run_cli, state_directory, binding_path, bound_workspace, paused


def handle(data, ep, root):
    observed_cwd = str(Path(data["cwd"]).resolve())
    cwd = bound_workspace(root, data["session_id"], observed_cwd)
    state = state_directory(root, data["session_id"], cwd)
    mailbox = str(state / "mailbox")
    if data["hook_event_name"] == "SessionStart":
        if cwd != observed_cwd:
            return paused(f"Resume this EDSL survey session from its original workspace: {cwd}")
        existing = os.environ.get("EP_USER_INPUT_DIR")
        if existing and not Path(existing).resolve().is_relative_to(Path(root).resolve()):
            return {}
        env_file = os.environ.get("CLAUDE_ENV_FILE")
        if not env_file:
            return paused("The EDSL terminal adapter needs Claude Code's session environment file.")
        # Fail early if this ep is too old or misconfigured. Missing mailbox is idle.
        run_cli(ep, cwd, ["user-input", "pending", "--directory", mailbox])
        save(binding_path(root, data["session_id"]), {"workspace_root": cwd})
        with open(env_file, "a") as stream:
            stream.write(f"export EP_USER_INPUT_DIR={shlex.quote(mailbox)}\n")
            stream.write(f"export EP_WORKSPACE_ROOT={shlex.quote(cwd)}\n")
        return {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext":
            "EDSL user survey forms are connected. Use them only when the user asks to answer or take a survey "
            "themselves; to show or review a survey, display it in the chat. Never change a survey to suit the "
            f"forms. To collect the user's answers, run {shlex.quote(ep)} ask SURVEY.ep --output ANSWERS.json "
            "alone in its shell invocation and tool batch. A hook renders the saved Survey through native forms, "
            "waits for actual user input, validates it, and returns a receipt. Never fabricate or submit answers "
            "yourself. Dismissing a form pauses the turn. A new user message resumes pending questions. "
            "Use existing Surveys unchanged when requested. Use ep skills show expectedparrot for EDSL guidance "
            "and ep inspect for packages; do not read .ep files as text."}}
    # No per-tool CLI startup cost until this session has adapter state.
    if not state.exists():
        return {}
    pending = run_cli(ep, cwd, ["user-input", "pending", "--directory", mailbox])["data"]
    draft = read(state / "draft.json") or {}
    if pending.get("request") or draft.get("submission"):
        return paused("An EDSL survey is still pending. Submit a new message to reopen the native form before continuing.")
    return {}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--ep", default="ep")
    parser.add_argument("--state-root", required=True)
    args = parser.parse_args()
    try:
        output = handle(json.load(sys.stdin), args.ep, Path(args.state_root))
    except Exception as exc:
        output = paused(f"EDSL adapter could not check its pending input: {exc}")
    print(json.dumps(output))


if __name__ == "__main__":
    main()
