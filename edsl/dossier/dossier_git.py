"""Git-backed ``.ep`` packages for Dossier objects.

A Dossier package is the dossier's ledger directory (``dossier.toml``, ``ledger/`` and
``artifacts/``) plus EDSL's ``manifest.json``, committed to Git and packed into one
``.ep`` file. The SQLite projection under ``.dossier/`` is never packaged: it is rebuilt
from the ledger when the dossier is opened.
"""

from __future__ import annotations

import io
import os
import shutil
import subprocess
import tarfile
import tempfile
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from edsl.base import BaseException as EDSLBaseException
from edsl.base import git_package as gitpkg
from edsl.base.git_accessor import GitBackedDescriptor, GitObjectSpec

if TYPE_CHECKING:
    from .dossier import Dossier

FORMAT_NAME = "edsl.dossier.git_package"
FORMAT_VERSION = 1
PACKAGE_SUFFIX = ".ep"
LEDGER_PATHS = ("dossier.toml", "ledger", "artifacts")
_WARNED_NESTED_PACKAGE_PATHS: set[Path] = set()


class DossierGitError(EDSLBaseException):
    """Raised when an underlying git command fails."""

    def __init__(self, command: list[str], stderr: str = "", stdout: str = "") -> None:
        details = (stderr or stdout or "").strip()
        message = f"Git command failed: {' '.join(command)}"
        if details:
            message = f"{message}\n{details}"
        super().__init__(message, show_docs=False)


class DossierGitNestedRepoWarning(UserWarning):
    """Warning emitted when a Dossier package is nested in another Git repo."""


class DossierGitDescriptor(GitBackedDescriptor):
    def __init__(self) -> None:
        super().__init__(_git_spec)


class DossierGitPackage(gitpkg.GitPackage):
    def __init__(self, path: Path) -> None:
        super().__init__(
            path,
            package_suffix=PACKAGE_SUFFIX,
            object_type="Dossier",
            display_name=Path(path).stem,
            error_cls=DossierGitError,
        )

    def validate(self) -> dict:
        errors = _validate_package(self.path)
        return {"status": "ok" if not errors else "invalid", "errors": errors}


def _git_spec() -> GitObjectSpec:
    return GitObjectSpec(
        object_type="Dossier",
        package_suffix=PACKAGE_SUFFIX,
        default_name="dossier",
        error_cls=DossierGitError,
        warning_cls=DossierGitNestedRepoWarning,
        warned_paths=_WARNED_NESTED_PACKAGE_PATHS,
        package_cls=DossierGitPackage,
        read=_read_dossier,
        write=_write_dossier,
        refresh=_refresh_instance_from_loaded,
        accessor_key="_dossier_git_accessor",
        default_commit_message="Save Dossier",
    )


def ledger_files(root: Path) -> list[str]:
    """The dossier's ledger files, relative to ``root``, in a stable order.

    Symbolic links are refused, so packing never copies a file from outside the
    dossier (a link under artifacts/ to local credentials, for example).
    """
    names = []
    for top in LEDGER_PATHS:
        path = root / top
        if path.is_symlink():
            raise ValueError(f"Refusing symbolic link in dossier: {top}")
        if path.is_file():
            names.append(top)
        elif path.is_dir():
            for directory, subdirectories, files in os.walk(path, followlinks=False):
                for entry in [*subdirectories, *files]:
                    item = Path(directory) / entry
                    if item.is_symlink():
                        raise ValueError(
                            f"Refusing symbolic link in dossier: {item.relative_to(root).as_posix()}"
                        )
                names.extend(
                    (Path(directory) / name).relative_to(root).as_posix()
                    for name in files
                )
    return sorted(names)


def _write_dossier(path: Path, dossier: Dossier, **_kwargs) -> dict:
    """Mirror the dossier's ledger directory into the package worktree."""
    source = dossier.path
    wanted = set(ledger_files(source))
    for name in ledger_files(path):
        if name not in wanted:
            (path / name).unlink()
    for name in sorted(wanted):
        origin, target = source / name, path / name
        content = origin.read_bytes()
        if target.is_file() and target.read_bytes() == content:
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    (path / ".gitignore").write_text(".dossier/\n", encoding="utf-8")

    existing = gitpkg.read_manifest_file(path)
    manifest = {
        "format": FORMAT_NAME,
        "format_version": FORMAT_VERSION,
        "edsl_class_name": "Dossier",
        "object_type": "Dossier",
        "name": dossier.name,
        "project_id": dossier.project_id,
        "counts": dossier.counts(),
    }
    gitpkg.carry_package_metadata(existing, manifest)
    from edsl import __version__

    manifest["edsl_version"] = __version__
    gitpkg.write_manifest_dict(path, manifest)
    return {}


def _read_dossier(path: Path, ref: str) -> Dossier:
    """Materialize the package at ``ref`` into a fresh working directory."""
    manifest = gitpkg.read_json_at_ref(
        path, "manifest.json", ref, error_cls=DossierGitError
    )
    if manifest.get("format") != FORMAT_NAME:
        raise ValueError(f"Unsupported Dossier git package format: {manifest!r}")
    if manifest.get("format_version") != FORMAT_VERSION:
        raise ValueError(
            f"Unsupported Dossier git package version: {manifest.get('format_version')!r}"
        )
    from .dossier import Dossier, _own_tempdir

    owned = Path(tempfile.mkdtemp(prefix="edsl-dossier-"))
    try:
        destination = owned / "dossier"
        destination.mkdir()
        _extract_ref(path, ref, destination)
        dossier = Dossier(path=destination)
    except BaseException:
        shutil.rmtree(owned, ignore_errors=True)
        raise
    _own_tempdir(dossier, owned)
    return dossier


def _extract_ref(repo: Path, ref: str, destination: Path) -> None:
    """Write the ledger files at ``ref`` into ``destination``, rejecting unsafe paths.

    Only dossier.toml, ledger/ and artifacts/ are written; the package's manifest and
    .gitignore stay behind.
    """
    completed = subprocess.run(
        ["git", "-C", str(repo), "archive", "--format=tar", ref],
        capture_output=True,
        check=False,
    )
    if completed.returncode != 0:
        raise DossierGitError(
            ["git", "archive", ref],
            completed.stderr.decode(errors="replace"),
        )
    with tarfile.open(fileobj=io.BytesIO(completed.stdout)) as archive:
        root = destination.resolve()
        for member in archive.getmembers():
            relative = PurePosixPath(member.name)
            if member.name == "pax_global_header":
                continue
            if (
                relative.is_absolute()
                or any(part in {"", ".", ".."} for part in relative.parts)
                or any(character in member.name for character in "\\:\0")
            ):
                raise ValueError(f"Unsafe path in Dossier package: {member.name!r}")
            if relative.parts[0] not in LEDGER_PATHS:
                continue
            target = destination.joinpath(*relative.parts)
            if not target.resolve().is_relative_to(root):
                raise ValueError(f"Unsafe path in Dossier package: {member.name!r}")
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            elif member.isfile():
                target.parent.mkdir(parents=True, exist_ok=True)
                extracted = archive.extractfile(member)
                assert extracted is not None
                target.write_bytes(extracted.read())
            else:
                raise ValueError(f"Unsupported entry in Dossier package: {member.name}")


def _refresh_instance_from_loaded(instance: Dossier, loaded: Dossier) -> None:
    """Make ``instance`` the loaded dossier, moving temp-directory cleanup onto it."""
    from .dossier import _own_tempdir

    accessor = instance.__dict__.get("_dossier_git_accessor")
    previous = instance.__dict__.get("_owned_tempdir")
    previous_cleanup = instance.__dict__.get("_tempdir_cleanup")
    loaded_cleanup = loaded.__dict__.get("_tempdir_cleanup")
    instance.__dict__.update(loaded.__dict__)
    if accessor is not None:
        instance.__dict__["_dossier_git_accessor"] = accessor
    # The loaded object's finalizer would delete the directory instance now uses.
    instance.__dict__["_tempdir_cleanup"] = None
    if loaded_cleanup is not None and loaded_cleanup.detach() is not None:
        _own_tempdir(instance, loaded.__dict__["_owned_tempdir"])
    if previous is not None and previous != instance.__dict__.get("_owned_tempdir"):
        if previous_cleanup is not None:
            previous_cleanup()
        else:
            shutil.rmtree(previous, ignore_errors=True)


def _validate_package(path: Path) -> list[str]:
    errors: list[str] = []
    manifest = gitpkg.read_manifest_file(path)
    if not manifest:
        return ["missing or invalid manifest.json"]
    if manifest.get("format") != FORMAT_NAME:
        errors.append("invalid manifest format")
    if manifest.get("format_version") != FORMAT_VERSION:
        errors.append("invalid manifest format_version")
    if not (path / "dossier.toml").is_file():
        errors.append("missing dossier.toml")
        return errors
    from .ledger.errors import DossierError
    from .ledger.ledger import LedgerRepository

    try:
        LedgerRepository(path).validate()
    except DossierError as error:
        errors.append(f"{error.code}: {error.message}")
    return errors
