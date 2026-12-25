"""Exercise installer dependency arguments without installing or authenticating."""

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


@pytest.mark.parametrize("use_uv", [False, True])
@pytest.mark.parametrize("local_checkout", [False, True])
def test_installer_keeps_provider_sdks_optional(tmp_path, use_uv, local_checkout):
    script = Path(__file__).resolve().parents[1] / "harnesses/install.sh"
    binaries = tmp_path / "bin"
    binaries.mkdir()
    for name in ("codex", "curl"):
        stub = binaries / name
        stub.write_text("#!/bin/sh\nexit 0\n")
        stub.chmod(0o755)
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
        ["/bin/bash", str(script), "codex", "--setup", "project"],
        cwd=tmp_path, env=env, capture_output=True, text=True,
    )
    assert result.returncode == 71, result.stdout + result.stderr
    args = json.loads(captured.read_text())
    assert args[0] == ("pip" if use_uv else "-m")
    expected = env.get("EDSL_REQUIREMENT", "edsl @ git+https://github.com/expectedparrot/edsl.git@main")
    assert args[args.index("--upgrade") + 1:] == [expected]


@pytest.mark.parametrize("setup", [[], ["--setup", "full"]], ids=["default", "full"])
def test_codex_installed_skills(tmp_path, setup):
    """Exercise the real installer and skill CLI in a disposable home without network access."""
    root = Path(__file__).resolve().parents[1]
    binaries = tmp_path / ".local/share/edsl/harness-venv/bin"
    binaries.mkdir(parents=True)
    python = binaries / "python"
    python.write_text('#!/bin/sh\nexec "$TEST_PYTHON" "$@"\n')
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
