"""Git-backed FileTree packages with readable text and immutable SHA-256 assets."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import shutil
import tempfile
import zipfile

from edsl.base import git_package as gitpkg
from edsl.base.git_accessor import (
    GitBackedDescriptor,
    GitBackedInstanceAccessor,
    GitObjectSpec,
)

_FORMAT = "edsl.file_tree.git_package"
_WARNED = set()


def _text_path(name):
    # A captured .gitignore or .gitattributes must remain ordinary user data.
    parts = [p.replace("%", "%25") for p in name.split("/")]
    return "text/" + "/".join("%2E" + p[1:] if p.startswith(".") else p for p in parts)


def _check_format(manifest):
    if manifest.get("format") != _FORMAT or manifest.get("format_version") != 1:
        raise ValueError("Expected a version 1 FileTree package")


def _write(path, tree):
    previous = gitpkg.read_manifest_file(path)
    if gitpkg.has_commits(path):
        _check_format(previous)
    for dirname in ("text", "blobs"):
        if (path / dirname).exists():
            shutil.rmtree(path / dirname)

    # Bypass machine-specific ignore rules, filters, and newline conversion.
    # The immutable assets travel with normal Git clones and have no text diffs.
    (path / ".gitattributes").write_text(
        "* -text -ident -filter -working-tree-encoding -export-ignore -export-subst\n"
        "blobs/** -diff -delta -merge\n",
        encoding="ascii",
    )
    entries = {}
    for name in tree:
        value = tree[name]
        if isinstance(value, str):
            entries[name] = "text"
            dest = path / _text_path(name)
            dest.parent.mkdir(parents=True, exist_ok=True)
            with dest.open("xb") as stream:
                stream.write(value.encode("utf-8"))
        else:
            digest = hashlib.sha256(value).hexdigest()
            entries[name] = digest
            dest = path / "blobs" / digest
            if not dest.exists():
                dest.parent.mkdir(exist_ok=True)
                dest.write_bytes(value)

    index = {
        "files": entries,
        "directories": list(tree.directories),
        "executables": sorted(tree.executables),
    }
    (path / "tree.json").write_text(
        json.dumps(index, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    from edsl import __version__

    manifest = dict(
        format=_FORMAT,
        format_version=1,
        object_type="FileTree",
        edsl_class_name="FileTree",
        edsl_version=__version__,
    )
    gitpkg.carry_package_metadata(previous, manifest)
    gitpkg.write_manifest_dict(path, manifest)
    paths = [p for p in ("text", "blobs") if (path / p).exists()]
    gitpkg.git(
        path, "add", "-f", "--", ".gitattributes", "manifest.json", "tree.json", *paths
    )
    return {}


def _read(path, ref):
    from .file_tree import FileTree, validate_path

    if not ref or ref.startswith("-"):
        raise ValueError("Expected a Git revision")
    commit = gitpkg.resolve_commit(path, ref)
    _check_format(
        gitpkg.read_json_at_ref(
            path, "manifest.json", commit, error_cls=gitpkg.GitPackageError
        )
    )
    files = {}
    blobs = {}
    # Read one committed snapshot without checking it out or extracting user paths.
    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(tmp) / "snapshot.zip"
        gitpkg.git(path, "archive", "--format=zip", "-0", "-o", str(archive), commit)
        with zipfile.ZipFile(archive) as snapshot:
            index = json.loads(snapshot.read("tree.json"))
            for name, pointer in index["files"].items():
                validate_path(name)
                if pointer == "text":
                    files[name] = snapshot.read(_text_path(name)).decode("utf-8")
                elif isinstance(pointer, str) and re.fullmatch("[a-f0-9]{64}", pointer):
                    if pointer not in blobs:
                        content = snapshot.read("blobs/" + pointer)
                        if hashlib.sha256(content).hexdigest() != pointer:
                            raise ValueError(
                                f"FileTree blob hash mismatch for {name!r}"
                            )
                        blobs[pointer] = content
                    files[name] = blobs[pointer]
                else:
                    raise ValueError(f"Invalid FileTree pointer for {name!r}")
    return FileTree(
        files, directories=index["directories"], executables=index["executables"]
    )


class FileTreePackage(gitpkg.GitPackage):
    def __init__(self, path):
        super().__init__(path, package_suffix=".ep", object_type="FileTree")

    def validate(self):
        try:
            _read(self.path, "HEAD")
        except (
            ValueError,
            KeyError,
            TypeError,
            OSError,
            gitpkg.GitPackageError,
        ) as exc:
            return {"status": "invalid", "errors": [str(exc)]}
        return {"status": "ok", "errors": []}


def _refresh(instance, loaded):
    instance._files = loaded._files
    instance._directories = loaded.directories
    instance._executables = loaded.executables


class FileTreeAccessor(GitBackedInstanceAccessor):
    def save(self, path=None, message="", *, sync_coop=True):
        from filelock import FileLock

        destination = self._spec.normalize_path(
            path or self.path or self._spec.default_path()
        )
        destination.parent.mkdir(parents=True, exist_ok=True)
        lock = destination.with_name(f".{destination.name}.lock")
        with FileLock(str(lock), timeout=30):
            # Each save supplies a complete snapshot. Append it to the latest
            # on-disk history, including commits added by another writer.
            self.worktree_path = None
            return super().save(destination, message=message, sync_coop=sync_coop)


def file_tree_git():
    return GitBackedDescriptor(
        lambda: GitObjectSpec(
            object_type="FileTree",
            package_suffix=".ep",
            default_name="file_tree",
            error_cls=gitpkg.GitPackageError,
            warning_cls=gitpkg.GitNestedRepoWarning,
            warned_paths=_WARNED,
            package_cls=FileTreePackage,
            read=_read,
            write=_write,
            refresh=_refresh,
            accessor_key="_file_tree_git_accessor",
            default_commit_message="Save FileTree",
        ),
        instance_accessor=FileTreeAccessor,
    )
