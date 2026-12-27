"""Say which optional package is missing and how to install it."""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import shlex
import shutil
import sys


def install_command(*arguments: str) -> str:
    """Return a command that installs into the Python running this code.

    The agent installer creates environments without pip, and may keep a
    private copy of uv that is not on PATH (see harnesses/install.sh).
    """
    if importlib.util.find_spec("pip") is not None:
        command = [sys.executable, "-m", "pip", "install", *arguments]
    else:
        data_home = os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share"
        private_uv = Path(data_home) / "edsl" / "uv" / "uv"
        uv = "uv"
        if shutil.which("uv") is None and private_uv.is_file():
            uv = str(private_uv)
        command = [uv, "pip", "install", "--python", sys.executable, *arguments]
    return shlex.join(command)


def browser_command() -> str:
    """Return a command that downloads the browser Playwright drives.

    EDSL runs the browser without a window, so the smaller headless build is enough.
    """
    return shlex.join(
        [sys.executable, "-m", "playwright", "install", "--only-shell", "chromium"]
    )


def playwright_command() -> str:
    """Return a command that installs Playwright and its browser."""
    return f"{install_command('edsl[screenshots]')} && {browser_command()}"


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
