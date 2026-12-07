"""Describe the interpreter and EDSL source used by the running CLI."""

import json
import os
import platform
import re
import shutil
import subprocess
import sys
from importlib import metadata
from pathlib import Path


def _revision(package):
    root = package.parent
    if (root / ".git").exists():
        try:
            return subprocess.check_output(
                ["git", "-C", str(root), "rev-parse", "--verify", "HEAD"],
                # A hook or another package can export repository overrides.
                # Identify this checkout independently of those inherited values.
                env={key: value for key, value in os.environ.items() if not key.startswith("GIT_")},
                text=True,
                stderr=subprocess.DEVNULL,
                timeout=2,
            ).strip()
        except (OSError, subprocess.SubprocessError):
            return None
    try:
        dist = metadata.distribution("edsl")
        if (
            Path(dist.locate_file("edsl/__init__.py")).resolve()
            != package / "__init__.py"
        ):
            return None
        # PEP 610 includes a source URL which may contain credentials. Only
        # return the commit hash for the distribution that provided this module.
        direct = json.loads(dist.read_text("direct_url.json") or "{}")
        vcs = direct.get("vcs_info", {})
        commit = vcs.get("commit_id")
        if (
            vcs.get("vcs") == "git"
            and isinstance(commit, str)
            and re.fullmatch(r"[0-9a-fA-F]{40}|[0-9a-fA-F]{64}", commit)
        ):
            return commit
    except (OSError, ValueError, AttributeError, metadata.PackageNotFoundError):
        pass
    return None


def installation_info():
    import edsl

    package = Path(edsl.__file__).resolve().parent
    entry = Path(sys.argv[0])
    return {
        "entry_point": str(
            entry.absolute() if entry.exists() else shutil.which(str(entry)) or entry
        ),
        "python_executable": sys.executable,
        "python_version": platform.python_version(),
        "python_prefix": sys.prefix,
        "package_directory": str(package),
        "source_revision": _revision(package),
    }
