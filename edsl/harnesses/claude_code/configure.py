"""Generate a Claude plugin bound to one installed ep/Python pair."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys


def configure(target, ep, root, python=sys.executable):
    target = Path(target).resolve()
    ep = str(Path(ep).absolute())
    root = str(Path(root).resolve())
    source = Path(__file__).parent
    for name in ("adapter.py", "server.py", "hook.py", "README.md"):
        target.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / name, target / name)
    shutil.copyfile(source.parent / "mcp_forms/forms.py", target / "forms.py")
    for directory in (".claude-plugin", "hooks", "commands"):
        (target / directory).mkdir(exist_ok=True)
    # Exec-form hooks avoid interpolating paths through a shell.
    command = {"type": "command", "command": python,
               "args": ["${CLAUDE_PLUGIN_ROOT}/hook.py", "--ep", ep, "--state-root", root],
               "onFailure": "block"}
    server = "plugin:edsl-user-input:forms"

    def collect(event):
        # These run on every prompt and Bash call. If the forms server is down, let the
        # session continue; hook.py still pauses tool calls while a survey is pending.
        return {"type": "mcp_tool", "server": server, "tool": "collect",
                "input": {"session_id": "${session_id}", "cwd": "${cwd}", "event": event},
                "timeout": 86400, "onFailure": "continue", "statusMessage": "Waiting for your EDSL survey answers"}

    hooks = {"SessionStart": [{"hooks": [command]}],
             "PostToolUse": [{"matcher": "Bash", "hooks": [collect("PostToolUse")]}],
             "UserPromptSubmit": [{"hooks": [collect("UserPromptSubmit")]}],
             "PreToolUse": [{"hooks": [command]}], "Stop": [{"hooks": [command]}]}
    (target / "hooks/hooks.json").write_text(json.dumps({"hooks": hooks}, indent=2))
    revision = hashlib.sha256((ep + python + root + (source.parent / "mcp_forms/forms.py").read_text() + ''.join((source / name).read_text() for name in ("adapter.py", "server.py", "hook.py", "configure.py"))).encode()).hexdigest()[:12]
    manifest = {"name": "edsl-user-input", "version": f"0.1.0-dev.{revision}", "license": "MIT", "description": "Native user forms for ep ask surveys",
                "author": {"name": "Expected Parrot"}, "mcpServers": {"forms": {
                    "command": python, "args": ["${CLAUDE_PLUGIN_ROOT}/server.py", "--ep", ep, "--state-root", root],
                }}}
    (target / ".claude-plugin/plugin.json").write_text(json.dumps(manifest, indent=2))
    (target / "commands/ask.md").write_text('''---
description: Ask the user a saved EDSL Survey through native forms
argument-hint: path/to/survey.ep
---
Administer the saved EDSL Survey at $ARGUMENTS (default bakery-demo.ep) using
`ep ask PATH --output UNIQUE_ANSWERS.json`. Use a new output filename in the
workspace. Run that command alone in its tool batch. The installed hook asks
the actual user through native forms and returns the validated receipt.
Do not construct, edit, or answer the survey yourself. Summarize only the receipt.
''')
    (target / "commands/respond.md").write_text('''---
description: Resume a paused EDSL user survey
---
The UserPromptSubmit hook reopens any pending EDSL survey before this turn.
Use the returned receipt, if any, to report its completion status. Do not invent
answers or call ep user-input respond yourself. If no request is pending, say so.
''')
    return target


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--ep", required=True)
    parser.add_argument("--target", required=True)
    parser.add_argument("--state-root", default=str(Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "edsl/claude-code"))
    args = parser.parse_args()
    print(configure(args.target, args.ep, args.state_root))


if __name__ == "__main__":
    main()
