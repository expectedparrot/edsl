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


def _executable(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(0o755)


@pytest.mark.parametrize("supported, existing_env", [
    (None, False), (None, True), ("python3.12", False), ("python3.12", True),
])
def test_installer_avoids_unsupported_python(tmp_path, supported, existing_env):
    """Without uv, find a supported Python or download one, and replace a stale environment."""
    script = Path(__file__).resolve().parents[1] / "harnesses/install.sh"
    binaries = tmp_path / "bin"
    log = tmp_path / "log"
    # Shadow every candidate so the machine's own Pythons cannot affect the result.
    for name in ("python3", "python3.13", "python3.12", "python3.11", "python3.10"):
        version_status = 0 if name == supported else 3
        _executable(binaries / name, f'''#!/bin/sh
[ "$1" = -c ] && exit {version_status}
echo "{name} $*" >> "{log}"
exit 71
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
        _executable(environment / "bin/python", "#!/bin/sh\nexit 3\n")
        (environment / "pyvenv.cfg").write_text("version = 3.14.2\n")
    env = dict(os.environ, HOME=str(tmp_path / "home"), PATH=f"{binaries}:/usr/bin:/bin")
    env.pop("XDG_DATA_HOME", None)
    result = subprocess.run(
        ["/bin/bash", str(script), "codex", "--setup", "project"],
        cwd=tmp_path, env=env, capture_output=True, text=True,
    )
    assert result.returncode == 71, result.stdout + result.stderr
    expected = f"{supported} -m venv" if supported else "uv venv --python 3.12"
    assert log.read_text().startswith(f"{expected} {environment}")
    assert not environment.exists()
