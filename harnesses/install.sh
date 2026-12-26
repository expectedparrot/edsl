#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat <<'USAGE'
Install EDSL from GitHub main (or EDSL_REQUIREMENT),
authenticate with Expected Parrot,
and install the expectedparrot skill for one coding harness.

Usage: bash harnesses/install.sh <harness> [--setup user|full|project] [--launch]

Harnesses: codex, claude-code, opencode, pi, antigravity, fx, muse, vibe, copilot, cursor, amp, kiro, cline

user:    one EDSL installation for all projects; the agent gets only the
         expectedparrot skill, which looks up other guidance with ep (default)
full:    the same installation, with every bundled skill linked in user skills
project: link every bundled skill in this project, using its .edsl-venv
USAGE
}

if [[ $# -lt 1 ]]; then
  usage >&2
  exit 2
fi

harness=$1
shift
launch=false
setup=user
while [[ $# -gt 0 ]]; do
  case "$1" in
    --launch) launch=true ;;
    --setup)
      case "${2:-}" in
        user|full|project) setup=$2; shift ;;
        # router used the project environment; user now gives the same single skill account-wide.
        router) setup=user; shift ;;
        *) usage >&2; exit 2 ;;
      esac ;;
    *) usage >&2; exit 2 ;;
  esac
  shift
done
case "$harness" in
  codex|muse|vibe|copilot|amp)
    command_name=$harness
    install_kind=$harness
    project_skill_dir="$PWD/.agents/skills"
    skill_dir="$HOME/.agents/skills"
    ;;
  cursor)
    command_name=cursor-agent
    install_kind=cursor
    project_skill_dir="$PWD/.cursor/skills"
    skill_dir="$HOME/.cursor/skills"
    ;;
  kiro)
    command_name=kiro-cli
    install_kind=kiro
    project_skill_dir="$PWD/.kiro/skills"
    skill_dir="$HOME/.kiro/skills"
    ;;
  cline)
    command_name=cline
    install_kind=cline
    project_skill_dir="$PWD/.cline/skills"
    skill_dir="$HOME/.cline/skills"
    ;;
  claude-code)
    command_name=claude
    install_kind=claude-code
    project_skill_dir="$PWD/.claude/skills"
    skill_dir="${CLAUDE_CONFIG_DIR:-$HOME/.claude}/skills"
    ;;
  opencode)
    command_name=opencode
    install_kind=opencode
    project_skill_dir="$PWD/.opencode/skills"
    skill_dir="$HOME/.config/opencode/skills"
    ;;
  pi)
    command_name=pi
    install_kind=pi
    project_skill_dir="$PWD/.pi/skills"
    skill_dir="$HOME/.pi/agent/skills"
    ;;
  antigravity)
    command_name=agy
    install_kind=antigravity
    project_skill_dir="$PWD/.agents/skills"
    skill_dir="$HOME/.gemini/config/skills"
    ;;
  fx)
    command_name=fx
    install_kind=fx
    project_skill_dir="$PWD/.fx/skills"
    skill_dir="$HOME/.fx/skills"
    ;;
  -h|--help|help)
    usage
    exit 0
    ;;
  *)
    printf 'Unknown harness: %s\n\n' "$harness" >&2
    usage >&2
    exit 2
    ;;
esac

shared_env="${XDG_DATA_HOME:-$HOME/.local/share}/edsl/harness-venv"
case "$setup" in
  user|full) edsl_env=$shared_env ;;
  project) skill_dir=$project_skill_dir; edsl_env="$PWD/.edsl-venv" ;;
esac

user_ep=$(command -v ep || true)
original_path=$PATH
if ! command -v curl >/dev/null 2>&1; then
  printf 'curl is required to install the selected harness.\n' >&2
  exit 1
fi

if ! command -v "$command_name" >/dev/null 2>&1; then
  printf 'Installing %s...\n' "$harness"
  case "$install_kind" in
    codex) curl -fsSL https://chatgpt.com/codex/install.sh | sh ;;
    copilot) curl -fsSL https://gh.io/copilot-install | PREFIX="$HOME/.local" bash ;;
    cursor) curl -fsSL https://cursor.com/install | bash ;;
    amp) curl -fsSL https://ampcode.com/install.sh | bash ;;
    kiro) curl -fsSL https://cli.kiro.dev/install | bash ;;
    cline)
      if ! command -v npm >/dev/null 2>&1; then
        echo 'Cline installation requires npm. Install Node.js from https://nodejs.org/ and rerun this command.' >&2
        exit 1
      fi
      npm install --global --prefix "$HOME/.local" cline
      ;;
    muse) curl -fsSL https://dev.meta.ai/install.sh | bash ;;
    vibe) curl -fsSL https://mistral.ai/vibe/install.sh | PATH="$HOME/.local/bin:$PATH" bash ;;
    claude-code) curl -fsSL https://claude.ai/install.sh | bash ;;
    opencode) curl -fsSL https://opencode.ai/v2/install | bash ;;
    pi) curl -fsSL https://pi.dev/install.sh | sh ;;
    antigravity) curl -fsSL https://antigravity.google/cli/install.sh | bash ;;
    fx) curl -fsSL https://fx.sh/setup.sh | bash ;;
  esac
  export PATH="$HOME/.local/bin:$HOME/.bun/bin:$HOME/.cargo/bin:$PATH"
fi

if [[ "$harness" == claude-code ]]; then
  claude_version=$(claude --version)
  # Compared in bash, since Python may not be installed yet.
  if ! [[ "$claude_version" =~ ([0-9]+)\.([0-9]+)\.([0-9]+) ]] ||
    (( BASH_REMATCH[1] * 1000000000 + BASH_REMATCH[2] * 1000000 + BASH_REMATCH[3] < 2001000328 ))
  then
    printf 'The EDSL native forms adapter requires Claude Code 2.1.328+. Run claude update, then rerun setup.\n' >&2
    exit 1
  fi
fi

# Exit status 3 means the interpreter runs but is outside EDSL's supported range.
# Keep this range in sync with pyproject.toml.
check_python() {
  "$1" -c 'import sys; sys.exit(0 if (3, 10) <= sys.version_info[:2] < (3, 14) else 3)' >/dev/null 2>&1
}

# An earlier run installed this private copy; see below.
private_uv="${XDG_DATA_HOME:-$HOME/.local/share}/edsl/uv"
if ! command -v uv >/dev/null 2>&1 && [[ -x "$private_uv/uv" ]]; then
  export PATH="$private_uv:$PATH"
fi

# Rebuild an environment that a failed run left with an unsupported Python or without pip.
if [[ -x "$edsl_env/bin/python" && -f "$edsl_env/pyvenv.cfg" ]]; then
  env_status=0
  check_python "$edsl_env/bin/python" || env_status=$?
  if [[ $env_status -eq 3 ]] || {
    ! command -v uv >/dev/null 2>&1 && ! "$edsl_env/bin/python" -m pip --version >/dev/null 2>&1
  }; then
    printf 'Rebuilding %s, which EDSL cannot use.\n' "$edsl_env"
    rm -rf "$edsl_env"
  fi
fi

if [[ ! -x "$edsl_env/bin/python" ]] && ! command -v uv >/dev/null 2>&1; then
  for candidate in python3 python3.13 python3.12 python3.11 python3.10; do
    if command -v "$candidate" >/dev/null 2>&1 && check_python "$candidate"; then
      if "$candidate" -m venv "$edsl_env" >/dev/null 2>&1; then break; fi
      # Debian and Ubuntu package venv separately, and leave a partial environment.
      rm -rf "$edsl_env"
    fi
  done
  if [[ ! -x "$edsl_env/bin/python" ]]; then
    # Unmanaged: no shell profile changes and nothing added to the user's PATH.
    printf 'EDSL needs Python 3.10-3.13 with venv. Downloading a private copy...\n'
    curl -fsSL https://astral.sh/uv/install.sh | UV_UNMANAGED_INSTALL="$private_uv" sh
    export PATH="$private_uv:$PATH"
  fi
fi
if [[ ! -x "$edsl_env/bin/python" ]]; then
  uv venv --python 3.12 "$edsl_env"
fi
export VIRTUAL_ENV="$edsl_env"
export PATH="$edsl_env/bin:$PATH"

edsl_requirement=${EDSL_REQUIREMENT:-'edsl @ git+https://github.com/expectedparrot/edsl.git@main'}
printf 'Installing EDSL from %s...\n' "$edsl_requirement"
if command -v uv >/dev/null 2>&1; then
  uv pip install --python "$edsl_env/bin/python" --upgrade "$edsl_requirement"
else
  "$edsl_env/bin/python" -m pip install --upgrade "$edsl_requirement"
fi

# The console script imports the installed package even inside another EDSL checkout.
edsl_cli="$edsl_env/bin/ep"
printf 'Checking Expected Parrot authentication...\n'
if auth_status=$("$edsl_cli" auth status); then
  :
else
  printf '%s\n' "$auth_status" >&2
  printf 'Could not check Expected Parrot authentication.\n' >&2
  exit 1
fi
if printf '%s' "$auth_status" | "$edsl_env/bin/python" -c '
import json, sys
try:
    result = json.load(sys.stdin)
except Exception:
    raise SystemExit(2)
if result.get("status") != "ok":
    raise SystemExit(2)
raise SystemExit(0 if result.get("data", {}).get("authenticated") else 1)
'; then
  :
else
  auth_rc=$?
  if [[ $auth_rc -eq 2 ]]; then
    printf 'Could not read a successful JSON response from `ep auth status`.\n' >&2
    exit 1
  fi
  if [[ "$auth_status" == *'"key_status": "rejected"'* ]]; then
    # Login replaces a key that came from a project .env, so keep the new one out of git.
    env_file=$(printf '%s' "$auth_status" | "$edsl_env/bin/python" -c '
import json, os, sys
path = json.load(sys.stdin)["data"].get("api_key_path") or ""
print(path if os.path.basename(path) == ".env" else "")
')
    env_dir=$(dirname "$env_file")
    if [[ -n "$env_file" ]] && git -C "$env_dir" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
      if git -C "$env_dir" ls-files --error-unmatch -- .env >/dev/null 2>&1; then
        printf 'Expected Parrot did not accept the key in %s, and git tracks that file. Remove EXPECTED_PARROT_API_KEY from it and rerun setup.\n' "$env_file" >&2
        exit 1
      fi
      if ! git -C "$env_dir" check-ignore -q -- .env; then
        exclude_file=$(cd "$env_dir" && git rev-parse --path-format=absolute --git-path info/exclude)
        mkdir -p "$(dirname "$exclude_file")"
        printf '\n.env\n' >> "$exclude_file"
      fi
    fi
    printf 'Expected Parrot did not accept your saved key. Starting browser login...\n'
    if [[ -n "${EXPECTED_PARROT_API_KEY:-}" ]]; then
      printf 'Your shell sets EXPECTED_PARROT_API_KEY, which overrides the key you sign in with. Remove it from your shell afterwards.\n'
    fi
  else
    printf 'No Expected Parrot key is configured. Starting browser login...\n'
  fi
  "$edsl_cli" auth login
fi

if [[ "$setup" == user ]]; then
  # The copy records this ep, since an agent's shell may not have ~/.local/bin on PATH.
  skill_args=(--skill expectedparrot --executable "$edsl_cli")
else
  skill_args=(--link)
fi
printf 'Installing EDSL skills (%s) in %s...\n' "$setup" "$skill_dir"
if skill_install=$("$edsl_cli" skills install --target "$skill_dir" "${skill_args[@]}"); then
  :
else
  printf '%s\n' "$skill_install" >&2
  printf 'Could not install the EDSL skills.\n' >&2
  exit 1
fi
printf '%s' "$skill_install" | "$edsl_env/bin/python" -c '
import json, sys
try:
    result = json.load(sys.stdin)
except Exception as exc:
    print(f"Could not parse `ep skills install` JSON output: {exc}", file=sys.stderr)
    raise SystemExit(1)
if result.get("status") != "ok":
    print(result.get("error", {}).get("message", "EDSL skill installation failed"), file=sys.stderr)
    raise SystemExit(1)
'
printf '%s\n' "$skill_install"
if [[ "$harness" == pi ]]; then
  # Bind the extension to the same ep used for skill installation, including in a new shell.
  pi_extensions="${PI_CODING_AGENT_DIR:-$HOME/.pi/agent}/extensions"
  if [[ "$setup" == project ]]; then pi_extensions="$PWD/.pi/extensions"; fi
  "$edsl_env/bin/python" -I - "$edsl_cli" "$pi_extensions" <<'PYTHON'
import json
import os
import sys
from importlib.resources import files
from pathlib import Path
from tempfile import NamedTemporaryFile

for name in ("survey-preview", "user-input"):
    source = files("edsl").joinpath("harnesses", "pi", f"{name}.ts")
    if not source.is_file():
        sys.exit(f"The installed EDSL package is missing the Pi {name} extension.")
    target = Path(sys.argv[2]) / f"edsl-{name}.ts"
    target.parent.mkdir(parents=True, exist_ok=True)
    # Pi discovers these entry points at startup or on /reload.
    with NamedTemporaryFile("w", dir=target.parent, delete=False) as launcher:
        launcher.write(f"import register from {json.dumps(str(source))};\n")
        executable = json.dumps(os.path.abspath(sys.argv[1]))
        launcher.write(f"export default pi => register(pi, {executable});\n")
    os.replace(launcher.name, target)
    print(f"Installed Pi {name} in {target}")
PYTHON
fi
if [[ "$harness" == opencode ]]; then
  opencode_adapter="${XDG_DATA_HOME:-$HOME/.local/share}/edsl/opencode-user-input"
  if [[ "$setup" == project ]]; then opencode_adapter="$PWD/.opencode/edsl-user-input"; fi
  plugin_uri=$("$edsl_env/bin/python" -I - "$edsl_cli" "$opencode_adapter" <<'PYTHON'
import json
import sys
from importlib.resources import files
from pathlib import Path

target = Path(sys.argv[2]).resolve()
source = files("edsl").joinpath("harnesses", "opencode")
for name in ("server", "tui"):
    if not source.joinpath(f"{name}.ts").is_file():
        sys.exit(f"The installed EDSL package is missing the OpenCode {name} adapter.")
target.mkdir(parents=True, exist_ok=True)
for name in ("server", "tui"):
    module = Path(str(source.joinpath(f"{name}.ts"))).as_uri()
    executable = json.dumps(str(Path(sys.argv[1]).absolute()))
    (target / f"{name}.ts").write_text(
        f"import plugin from {json.dumps(module)};\n"
        f"export default {{...plugin, {name}: (api, options) => "
        f"plugin.{name}(api, {{...options, ep: {executable}}})}};\n"
    )
(target / "package.json").write_text(json.dumps({
    "name": "edsl-opencode-user-input", "version": "0.1.0", "private": True,
    "type": "module", "exports": {".": "./server.ts", "./server": "./server.ts", "./tui": "./tui.ts"},
}))
print(target.as_uri())
PYTHON
)
  plugin_args=()
  if [[ "$setup" != project ]]; then plugin_args+=(--global); fi
  # OpenCode preserves existing config and registers both package entry points.
  opencode plugin "${plugin_args[@]}" "$plugin_uri"
fi
if [[ "$harness" == claude-code ]]; then
  if command -v uv >/dev/null 2>&1; then
    uv pip install --python "$edsl_env/bin/python" 'mcp>=1.27,<2'
  else
    "$edsl_env/bin/python" -m pip install 'mcp>=1.27,<2'
  fi
  claude_marketplace="${XDG_DATA_HOME:-$HOME/.local/share}/edsl/claude-user-input"
  claude_scope=user
  if [[ "$setup" == project ]]; then
    claude_marketplace="$PWD/.claude/edsl-user-input"
    claude_scope=project
  fi
  "$edsl_env/bin/python" -I - "$edsl_cli" "$claude_marketplace" <<'PYTHON'
import json
import runpy
import sys
from importlib.resources import files
from pathlib import Path

source = files("edsl").joinpath("harnesses", "claude_code", "configure.py")
if not source.is_file():
    sys.exit("The installed EDSL package is missing the Claude Code user-input adapter.")
marketplace = Path(sys.argv[2]).resolve()
plugin = marketplace / "plugin"
sys.argv = [str(source), "--ep", sys.argv[1], "--target", str(plugin)]
runpy.run_path(str(source), run_name="__main__")
manifest = json.loads((plugin / ".claude-plugin/plugin.json").read_text())
(marketplace / ".claude-plugin").mkdir(parents=True, exist_ok=True)
(marketplace / ".claude-plugin/marketplace.json").write_text(json.dumps({
    "name": "edsl-local", "owner": {"name": "Expected Parrot"}, "plugins": [{
        "name": manifest["name"], "version": manifest["version"], "source": "./plugin",
        "description": manifest["description"],
    }],
}))
PYTHON
  claude plugin marketplace add "$claude_marketplace" --scope "$claude_scope"
  claude plugin install edsl-user-input@edsl-local --scope "$claude_scope"
  claude plugin update edsl-user-input@edsl-local --scope "$claude_scope"
fi
if [[ "$setup" != project ]]; then
  # Give new shells a stable entry point without replacing an existing command.
  user_bin="${XDG_BIN_HOME:-$HOME/.local/bin}"
  mkdir -p "$user_bin"
  if [[ ! -e "$user_bin/ep" && ! -L "$user_bin/ep" ]]; then
    ln -s "$edsl_cli" "$user_bin/ep"
  fi
  if [[ ! "$user_bin/ep" -ef "$edsl_cli" ]]; then
    printf 'An ep launcher already exists in %s. The shared EDSL command is %s.\n' "$user_bin" "$edsl_cli"
  elif [[ -n "$user_ep" && ! "$user_ep" -ef "$edsl_cli" ]]; then
    printf 'Your shell currently selects %s. To prefer shared EDSL, put %s first on PATH.\n' "$user_ep" "$user_bin"
  elif [[ ":$original_path:" != *":$user_bin:"* ]]; then
    printf 'For future shells, add %s to PATH to use ep from any project.\n' "$user_bin"
  fi
fi
if [[ "$launch" == true ]]; then
  if (: </dev/tty) 2>/dev/null; then
    printf 'Setup complete. Launching %s in %s...\n' "$command_name" "$PWD"
    exec "$command_name" < /dev/tty
  fi
fi
printf 'To start from this environment: PATH=%q:"$PATH" %q\n' "$edsl_env/bin" "$command_name"
