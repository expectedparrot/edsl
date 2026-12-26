"""Say which optional package is missing and how to install it."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import shlex
import shutil
import sys


def install_command(requirement: str) -> str:
    """Return a command that installs into the Python running this code.

    The agent installer creates environments without pip, and may keep a
    private copy of uv beside them.
    """
    if importlib.util.find_spec("pip") is not None:
        command = [sys.executable, "-m", "pip", "install", requirement]
    else:
        private_uv = Path(sys.prefix).parent / "uv" / "uv"
        uv = "uv"
        if shutil.which("uv") is None and private_uv.is_file():
            uv = str(private_uv)
        command = [uv, "pip", "install", "--python", sys.executable, requirement]
    return shlex.join(command)


def missing_package(purpose: str, requirement: str, exc: ImportError) -> ImportError:
    """Return an ImportError naming the package that could not be imported.

    >>> error = missing_package("Printing", "edsl[paper]", ImportError(name="reportlab"))
    >>> str(error).startswith("Printing needs the Python package 'reportlab'. Install it with: ")
    True
    """
    name = (exc.name or "").split(".")[0]
    needs = f"the Python package '{name}'" if name else f"{requirement} ({exc})"
    return ImportError(
        f"{purpose} needs {needs}. Install it with: {install_command(requirement)}",
        name=exc.name,
    )
