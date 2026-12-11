"""Register native survey tools in one Antigravity workspace."""

import argparse
import json
import os
from pathlib import Path
import sys
from filelock import FileLock

if __package__:
    from edsl.harnesses.mcp_forms.forms import save
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "mcp_forms"))
    from forms import save


def configure(ep, workspace, state_root, session="workspace", python=sys.executable):
    workspace = Path(workspace).resolve()
    if not workspace.is_dir():
        raise ValueError("Workspace must already exist.")
    source = Path(__file__).resolve().parent
    config_path = workspace / ".agents/mcp_config.json"
    config_path.parent.mkdir(exist_ok=True)
    server = {
        "command": python,
        "args": [
            str(source / "server.py"),
            "--ep",
            str(Path(ep).absolute()),
            "--workspace",
            str(workspace),
            "--state-root",
            str(Path(state_root).resolve()),
            "--session",
            session,
        ],
        "timeoutSeconds": 86400,
        "tools": {
            name: {"eager": True, "background": "off"}
            for name in ["ask_user_survey", "resume_user_survey"]
        },
    }
    with FileLock(str(config_path) + ".lock"):
        config = json.loads(config_path.read_text()) if config_path.exists() else {}
        servers = config.setdefault("mcpServers", {})
        existing = servers.get("edsl_user_input")
        if existing is not None and existing != server:
            raise ValueError(
                "edsl_user_input already has a different configuration. Review that entry before replacing it."
            )
        servers["edsl_user_input"] = server
        save(config_path, config)
    return config_path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--ep", required=True)
    parser.add_argument("--workspace", default=os.getcwd())
    parser.add_argument(
        "--state-root",
        default=str(
            Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state"))
            / "edsl/antigravity"
        ),
    )
    parser.add_argument("--session", default="workspace")
    args = parser.parse_args()
    print(configure(args.ep, args.workspace, args.state_root, args.session))


if __name__ == "__main__":
    main()
