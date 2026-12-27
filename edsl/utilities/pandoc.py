"""Find Pandoc: the user's own copy, or the one the agent install includes."""

from __future__ import annotations

import shutil

from .optional_packages import install_command


def pandoc_path() -> str:
    """Return the Pandoc executable to run.

    Falls back to the bare name, so a missing Pandoc raises FileNotFoundError.
    """
    found = shutil.which("pandoc")
    if found is None:
        try:
            import pypandoc

            found = pypandoc.get_pandoc_path()
        except (ImportError, OSError):
            pass
    return found or "pandoc"


def pandoc_missing(purpose: str) -> str:
    return (
        f"{purpose} needs Pandoc. Install it with: {install_command('pypandoc_binary')}"
    )
