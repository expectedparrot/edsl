"""Portability shims: Python 3.10 and Windows.

The ledger was written for Python 3.11 on Unix. EDSL supports Python 3.10 and Windows,
so the few platform-specific pieces live here.
"""

from __future__ import annotations

import json
import os
import re
from datetime import timezone

UTC = timezone.utc

try:  # Python 3.11+
    import tomllib as _tomllib
except ModuleNotFoundError:  # pragma: no cover - Python 3.10
    _tomllib = None


class TOMLDecodeError(ValueError):
    """Raised when knowledge.toml cannot be parsed."""


_TOML_LINE = re.compile(r'^([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(".*")\s*$')


def toml_loads(text: str) -> dict:
    """Parse knowledge.toml.

    The file holds only top-level string keys, written as JSON-escaped strings
    (see ProjectConfig.content), so Python 3.10 can read it without a TOML library.
    """
    if _tomllib is not None:
        try:
            return _tomllib.loads(text)
        except _tomllib.TOMLDecodeError as error:
            raise TOMLDecodeError(str(error)) from error
    document: dict[str, str] = {}
    for number, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        match = _TOML_LINE.match(stripped)
        if match is None:
            raise TOMLDecodeError(f"line {number}: expected key = \"string\"")
        key, raw = match.groups()
        if key in document:
            raise TOMLDecodeError(f"line {number}: duplicate key {key!r}")
        try:
            document[key] = json.loads(raw)
        except json.JSONDecodeError as error:
            raise TOMLDecodeError(f"line {number}: {error}") from error
    return document


_FRACTION = re.compile(r"\.(\d{1,6})(?=[Zz+-]|$)")


def pad_fraction(value: str) -> str:
    """Pad fractional seconds to six digits; Python 3.10's fromisoformat needs 3 or 6."""
    return _FRACTION.sub(lambda m: "." + m.group(1).ljust(6, "0"), value, count=1)


if os.name == "nt":  # pragma: no cover - exercised on Windows only
    import msvcrt

    def lock_file(descriptor: int, *, blocking: bool) -> None:
        """Lock the first byte of an open file. Raises BlockingIOError if busy."""
        os.lseek(descriptor, 0, os.SEEK_SET)
        mode = msvcrt.LK_LOCK if blocking else msvcrt.LK_NBLCK
        try:
            msvcrt.locking(descriptor, mode, 1)
        except OSError as error:
            raise BlockingIOError(str(error)) from error

    def unlock_file(descriptor: int) -> None:
        os.lseek(descriptor, 0, os.SEEK_SET)
        msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)

else:
    import fcntl

    def lock_file(descriptor: int, *, blocking: bool) -> None:
        """Take an exclusive lock. Raises BlockingIOError if busy and not blocking."""
        fcntl.flock(descriptor, fcntl.LOCK_EX if blocking else fcntl.LOCK_EX | fcntl.LOCK_NB)

    def unlock_file(descriptor: int) -> None:
        fcntl.flock(descriptor, fcntl.LOCK_UN)


def fsync_directory(path: str | os.PathLike[str]) -> None:
    """Flush a directory entry after a rename, where the platform supports it.

    Windows cannot open a directory with ``os.open``; there the rename itself is
    the durability point, so this does nothing.
    """
    if os.name == "nt":
        return
    directory = os.open(path, os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)
