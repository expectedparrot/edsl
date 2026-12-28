"""Exercise installer dependency arguments without installing or authenticating."""

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


@pytest.mark.parametrize("use_uv", [False, True])
@pytest.mark.parametrize("local_checkout", [False, True])
@pytest.mark.parametrize("harness, also", [("codex", []), ("claude-code", ["mcp>=1.27,<2"])])
def test_installer_includes_common_features(tmp_path, use_uv, local_checkout, harness, also):
    script = Path(__file__).resolve().parents[1] / "harnesses/install.sh"
    binaries = tmp_path / "bin"
    binaries.mkdir()
    for name in ("codex", "curl"):
        stub = binaries / name
        stub.write_text("#!/bin/sh\nexit 0\n")
        stub.chmod(0o755)
    _executable(binaries / "claude", "#!/bin/sh\necho '99.0.0 (Claude Code)'\n")
    environment_bin = tmp_path / ".edsl-venv/bin"
    environment_bin.mkdir(parents=True)
    captured = tmp_path / "install-args.json"
    capture_script = (
        f"#!{sys.executable}\n"
        "import json, sys\n"
        "from pathlib import Path\n"
        f"Path({str(captured)!r}).write_text(json.dumps(sys.argv[1:]))\n"
        "raise SystemExit(71)\n"
    )
    python = environment_bin / "python"
    python.write_text(capture_script)
    python.chmod(0o755)
    if use_uv:
        uv = binaries / "uv"
        uv.write_text(capture_script)
        uv.chmod(0o755)
    env = dict(os.environ, PATH=f"{binaries}:/usr/bin:/bin")
    env.pop("EDSL_REQUIREMENT", None)
    if local_checkout:
        env["EDSL_REQUIREMENT"] = str(tmp_path / "checkout with spaces")
    result = subprocess.run(
        ["/bin/bash", str(script), harness, "--setup", "project"],
        cwd=tmp_path, env=env, capture_output=True, text=True,
    )
    assert result.returncode == 71, result.stdout + result.stderr
    args = json.loads(captured.read_text())
    assert args[0] == ("pip" if use_uv else "-m")
    expected = env.get("EDSL_REQUIREMENT", "edsl[agent] @ git+https://github.com/expectedparrot/edsl.git@main")
    # One step, so that packages shared with mcp stay at versions EDSL supports.
    assert args[args.index("--upgrade") + 1:] == [expected, *also]


def _executable(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(0o755)


@pytest.mark.parametrize("supported, venv_works, existing_env", [
    (None, True, None), (None, True, "unsupported"), ("python3.12", True, None),
    ("python3.12", True, "unsupported"), ("python3.12", True, "no pip"),
    ("python3.12", False, None),
])
def test_installer_finds_a_usable_python(tmp_path, supported, venv_works, existing_env):
    """Without uv, use a supported Python or download one, and replace an unusable environment."""
    script = Path(__file__).resolve().parents[1] / "harnesses/install.sh"
    binaries = tmp_path / "bin"
    log = tmp_path / "log"
    # Shadow every candidate so the machine's own Pythons cannot affect the result.
    for name in ("python3", "python3.13", "python3.12", "python3.11", "python3.10"):
        # A failing venv leaves bin/python behind, as on Debian without python3-venv.
        _executable(binaries / name, f'''#!/bin/sh
[ "$1" = -c ] && exit {0 if name == supported else 3}
echo "{name} $*" >> "{log}"
mkdir -p "$3/bin"
printf '#!/bin/sh\\necho "env $*" >> "{log}"\\nexit 71\\n' > "$3/bin/python"
chmod +x "$3/bin/python"
exit {0 if venv_works else 1}
''')
    _executable(binaries / "codex", "#!/bin/sh\nexit 0\n")
    # Stands in for the uv installer, which creates uv in UV_UNMANAGED_INSTALL.
    _executable(binaries / "curl", f'''#!/bin/sh
cat <<'SH'
mkdir -p "$UV_UNMANAGED_INSTALL"
printf '#!/bin/sh\\necho "uv $*" >> "{log}"\\nexit 71\\n' > "$UV_UNMANAGED_INSTALL/uv"
chmod +x "$UV_UNMANAGED_INSTALL/uv"
SH
''')
    environment = tmp_path / ".edsl-venv"
    if existing_env:
        version_status = 3 if existing_env == "unsupported" else 0
        _executable(
            environment / "bin/python",
            f'#!/bin/sh\n[ "$1" = -c ] && exit {version_status}\nexit 1\n',
        )
        (environment / "pyvenv.cfg").write_text("version = test\n")
    env = dict(os.environ, HOME=str(tmp_path / "home"), PATH=f"{binaries}:/usr/bin:/bin")
    env.pop("XDG_DATA_HOME", None)
    result = subprocess.run(
        ["/bin/bash", str(script), "codex", "--setup", "project"],
        cwd=tmp_path, env=env, capture_output=True, text=True,
    )
    assert result.returncode == 71, result.stdout + result.stderr
    steps = [" ".join(line.split()[:3]) for line in log.read_text().splitlines()]
    expected = [f"{supported} -m venv"] if supported else []
    expected.append("env -m pip" if supported and venv_works else "uv venv --python")
    assert steps == expected


@pytest.mark.parametrize("version, accepted", [
    ("2.1.327 (Claude Code)", False), ("2.1.328 (Claude Code)", True),
    ("2.2.0 (Claude Code)", True), ("3.0.1 (Claude Code)", True), ("unknown", False),
])
def test_claude_version_check_does_not_need_python(tmp_path, version, accepted):
    script = Path(__file__).resolve().parents[1] / "harnesses/install.sh"
    binaries = tmp_path / "bin"
    _executable(binaries / "claude", f"#!/bin/sh\necho '{version}'\n")
    for name in ("curl", "python3"):
        _executable(binaries / name, "#!/bin/sh\nexit 1\n")
    _executable(binaries / "uv", "#!/bin/sh\nexit 71\n")
    result = subprocess.run(
        ["/bin/bash", str(script), "claude-code", "--setup", "project"],
        cwd=tmp_path, env=dict(os.environ, PATH=f"{binaries}:/usr/bin:/bin"),
        capture_output=True, text=True,
    )
    assert result.returncode == (71 if accepted else 1), result.stdout + result.stderr
    assert ("requires Claude Code" in result.stderr) is not accepted


@pytest.mark.parametrize("tracked", [True, False])
def test_login_keeps_a_replaced_env_key_out_of_git(tmp_path, tracked):
    script = Path(__file__).resolve().parents[1] / "harnesses/install.sh"
    repo = tmp_path / "repo"
    below = repo / "analysis"
    below.mkdir(parents=True)
    (repo / ".env").write_text("EXPECTED_PARROT_API_KEY=old\n")
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    if tracked:
        subprocess.run(["git", "-C", str(repo), "add", "-f", ".env"], check=True)
    binaries = tmp_path / "bin"
    for name in ("codex", "curl", "uv"):
        _executable(binaries / name, "#!/bin/sh\nexit 0\n")
    environment = below / ".edsl-venv/bin"
    _executable(environment / "python", f'#!/bin/sh\ncase "$*" in *playwright*) exit 0 ;; esac\nexec "{sys.executable}" "$@"\n')
    status = json.dumps({"status": "ok", "data": {
        "authenticated": False, "key_status": "rejected", "api_key_path": str(repo / ".env"),
    }}, indent=2)
    _executable(environment / "ep", f"""#!/bin/sh
[ "$2" = status ] && cat <<'JSON' && exit 0
{status}
JSON
[ "$2" = login ] && exit 72
exit 1
""")
    result = subprocess.run(
        ["/bin/bash", str(script), "codex", "--setup", "project"],
        cwd=below, env=dict(os.environ, PATH=f"{binaries}:/usr/bin:/bin"),
        capture_output=True, text=True,
    )
    # 72 means the login started.
    assert result.returncode == (1 if tracked else 72), result.stdout + result.stderr
    ignored = subprocess.run(["git", "-C", str(repo), "check-ignore", "-q", ".env"]).returncode == 0
    assert ignored is not tracked


def _finished_install(tmp_path, extra_path=(), status=None, uv="exit 0", agent_dir=None, browser="exit 1"):
    """Run a user install of Codex in which every external step is a stand-in."""
    script = Path(__file__).resolve().parents[1] / "harnesses/install.sh"
    home = tmp_path / "home"
    binaries = tmp_path / "bin"
    _executable((agent_dir or binaries) / "codex", "#!/bin/sh\nexit 0\n")
    _executable(binaries / "curl", "#!/bin/sh\nexit 0\n")
    _executable(binaries / "uv", f"#!/bin/sh\necho uv details\n{uv}\n")
    environment = home / ".local/share/edsl/harness-venv/bin"
    _executable(environment / "python", f"""#!/bin/sh
case "$*" in *playwright*) {browser} ;; esac
exec "{sys.executable}" "$@"
""")
    status = json.dumps(status or {"status": "ok", "data": {"authenticated": True, "username": "maya"}})
    skills = json.dumps({"status": "ok", "data": {"removed_links": {
        "/skills/a": "/old/edsl/skills/a", "/skills/b": "/old/edsl/skills/b"}}})
    _executable(environment / "ep", f"""#!/bin/sh
case "$1" in auth) echo '{status}' ;; skills) echo '{skills}' ;; esac
""")
    path = ":".join([*map(str, extra_path), str(binaries), "/usr/bin", "/bin"])
    env = {k: v for k, v in os.environ.items() if k not in ("XDG_DATA_HOME", "XDG_BIN_HOME", "EDSL_REQUIREMENT")}
    result = subprocess.run(
        ["/bin/bash", str(script), "codex"], cwd=tmp_path,
        env=dict(env, HOME=str(home), PATH=path), capture_output=True, text=True,
    )
    return result, home


def test_install_ends_with_what_to_do_next(tmp_path):
    result, _ = _finished_install(tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Replaced 2 skill links to /old/edsl/skills\n" in result.stdout
    assert "uv details" not in result.stdout + result.stderr
    assert result.stdout.endswith("""
✓ Expected Parrot is ready in Codex
  Signed in as maya

Next, open Codex in any folder:

  codex

Then try:

  Make a short survey about coffee habits and show it to me
""")


def test_install_gives_a_start_command_that_finds_this_ep(tmp_path):
    other = tmp_path / "other"
    _executable(other / "ep", "#!/bin/sh\nexit 0\n")
    result, home = _finished_install(tmp_path, [other])
    assert result.returncode == 0, result.stdout + result.stderr
    command = next(line.strip() for line in result.stdout.splitlines() if line.startswith("  PATH="))
    found = subprocess.run(
        ["/bin/bash", "-c", command.removesuffix(" codex") + "; command -v ep codex"],
        env={"PATH": f"{other}:{tmp_path / 'bin'}:/usr/bin:/bin"}, capture_output=True, text=True,
    ).stdout.split()
    assert found == [str(home / ".local/share/edsl/harness-venv/bin/ep"), str(tmp_path / "bin/codex")]
    assert f"finds another ep first:\n  {other / 'ep'}\n" in result.stdout
    assert f"put {home / '.local/bin'} first on your PATH" in result.stdout


@pytest.mark.parametrize("works", [True, False])
def test_install_continues_without_a_browser(tmp_path, works):
    ran = tmp_path / "browser-args"
    result, home = _finished_install(
        tmp_path, browser=f'[ "$1" = -c ] && exit 0; echo "$*" > "{ran}"; exit {0 if works else 1}')
    assert result.returncode == 0, result.stdout + result.stderr
    assert ran.read_text() == "-m playwright install --only-shell chromium\n"
    assert ("Could not download it." in result.stdout) is not works
    retry = f"{home}/.local/share/edsl/harness-venv/bin/python -m playwright install --only-shell chromium"
    assert (retry in result.stdout) is not works
    assert "Expected Parrot is ready in Codex" in result.stdout


def test_failed_step_shows_its_output(tmp_path):
    result, _ = _finished_install(tmp_path, uv="exit 9")
    assert result.returncode == 9
    assert "This step failed: Installing EDSL" in result.stderr
    assert "uv details" in result.stderr
    assert "is ready" not in result.stdout


def test_install_does_not_claim_an_unconfirmed_sign_in(tmp_path):
    result, _ = _finished_install(tmp_path, status={
        "status": "ok", "data": {"authenticated": True, "username": None, "key_status": "unchecked"}})
    assert "Signed in as" not in result.stdout
    assert "could not be confirmed" in result.stdout


@pytest.mark.parametrize("setup", [[], ["--setup", "full"]], ids=["default", "full"])
def test_codex_installed_skills(tmp_path, setup):
    """Exercise the real installer and skill CLI in a disposable home without network access."""
    root = Path(__file__).resolve().parents[1]
    binaries = tmp_path / ".local/share/edsl/harness-venv/bin"
    binaries.mkdir(parents=True)
    python = binaries / "python"
    python.write_text('#!/bin/sh\ncase "$*" in *playwright*) exit 0 ;; esac\nexec "$TEST_PYTHON" "$@"\n')
    python.chmod(0o755)
    for name in ("codex", "curl", "uv"):
        stub = binaries / name
        stub.write_text("#!/bin/sh\nexit 0\n")
        stub.chmod(0o755)
    cli = binaries / "ep"
    cli.write_text(
        '#!/bin/sh\n'
        'if [ "$1" = auth ]; then\n'
        '    echo \'{"status":"ok","data":{"authenticated":true}}\'\n'
        'else\n'
        '    exec python -m edsl "$@"\n'
        'fi\n'
    )
    cli.chmod(0o755)
    result = subprocess.run(
        ["/bin/bash", str(root / "harnesses/install.sh"), "codex", *setup],
        cwd=tmp_path,
        env={
            "HOME": str(tmp_path),
            "PATH": f"{binaries}:/usr/bin:/bin",
            "PYTHONPATH": str(root),
            "TEST_PYTHON": sys.executable,
        },
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    installed = tmp_path / ".agents/skills"
    bundled = {p.parent.name for p in (root / "edsl/skills").glob("*/SKILL.md")}
    assert {p.parent.name for p in installed.glob("*/SKILL.md")} == (
        bundled if setup else {"expectedparrot"}
    )
