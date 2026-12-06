"""Exercise installer dependency arguments without installing or authenticating."""

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


@pytest.mark.parametrize("use_uv", [False, True])
@pytest.mark.parametrize("local_checkout", [False, True])
def test_installer_includes_inference_for_default_and_override(tmp_path, use_uv, local_checkout):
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
    assert args[args.index("--upgrade") + 1:] == [expected, "edsl[inference]"]
