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


def asset_directory(worktree):
    return worktree / ".git" / "edsl-filetree" / "assets"


def _text_path(name):
    # A captured .gitignore or .gitattributes must remain ordinary user data.
    parts = [p.replace("%", "%25") for p in name.split("/")]
    return "text/" + "/".join("%2E" + p[1:] if p.startswith(".") else p for p in parts)


_ENTRY_KEYS = {"sha256", "size", "text", "executable"}


def parse_entries(index):
    """The validated ``files`` of a format 2 ``tree.json`` or published FileTree.

    Each path maps to ``{"sha256", "size"}``, plus ``"text": true`` for a
    readable text file and ``"executable": true`` for an executable one.
    """
    from .file_tree import validate_path

    files = index.get("files")
    if not isinstance(files, dict) or not isinstance(index.get("directories"), list):
        raise ValueError("Expected a FileTree index with files and directories")
    for name, entry in files.items():
        validate_path(name)
        if not (
            isinstance(entry, dict)
            and set(entry) <= _ENTRY_KEYS
            and isinstance(entry.get("sha256"), str)
            and re.fullmatch("[0-9a-f]{64}", entry["sha256"])
            and isinstance(entry.get("size"), int)
            and not isinstance(entry["size"], bool)
            and entry["size"] >= 0
            and entry.get("text", True) is True
            and entry.get("executable", True) is True
        ):
            raise ValueError(f"Invalid FileTree entry for {name!r}")
    return files


def check_content(name, entry, content):
    if (
        len(content) != entry["size"]
        or hashlib.sha256(content).hexdigest() != entry["sha256"]
    ):
        raise ValueError(f"FileTree content mismatch for {name!r}")


def _check_format(manifest):
    if manifest.get("format") != _FORMAT or manifest.get("format_version") not in (
        1,
        2,
    ):
        raise ValueError("Expected a version 1 or 2 FileTree package")


def _write(path, tree):
    previous = gitpkg.read_manifest_file(path)
    if gitpkg.has_commits(path):
        _check_format(previous)
    for dirname in ("text", "blobs"):
        if (path / dirname).exists():
            shutil.rmtree(path / dirname)

    # Bypass machine-specific ignore rules, filters, and newline conversion.
    # Package-local assets live outside the Git object database.
    (path / ".gitattributes").write_text(
        "* -text -ident -filter -working-tree-encoding -export-ignore -export-subst\n"
        "blobs/** -diff -delta -merge\n",
        encoding="ascii",
    )
    sources_path = asset_directory(path).parent / "sources.json"
    sources = json.loads(sources_path.read_text()) if sources_path.exists() else {}
    entries = {}
    for name in tree:
        value = tree[name]
        content = value.encode("utf-8") if isinstance(value, str) else value
        digest = hashlib.sha256(content).hexdigest()
        entry = entries[name] = {"sha256": digest, "size": len(content)}
        if name in tree.executables:
            entry["executable"] = True
        if isinstance(value, str):
            entry["text"] = True
            dest = path / _text_path(name)
            dest.parent.mkdir(parents=True, exist_ok=True)
            with dest.open("xb") as stream:
                stream.write(content)
        else:
            if name in tree._asset_sources:
                sources[digest] = tree._asset_sources[name]
            dest = asset_directory(path) / digest
            if not dest.exists():
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(value)
            elif dest.read_bytes() != value:
                raise ValueError(f"FileTree blob hash mismatch for {name!r}")

    if sources:
        sources_path.write_text(json.dumps(sources), encoding="utf-8")

    index = {"files": entries, "directories": list(tree.directories)}
    (path / "tree.json").write_text(
        json.dumps(index, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    from edsl import __version__

    manifest = dict(
        format=_FORMAT,
        format_version=2,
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
    from .file_tree import FileTree

    if not ref or ref.startswith("-"):
        raise ValueError("Expected a Git revision")
    commit = gitpkg.resolve_commit(path, ref)
    manifest = gitpkg.read_json_at_ref(
        path, "manifest.json", commit, error_cls=gitpkg.GitPackageError
    )
    _check_format(manifest)
    files = {}
    blobs = {}
    # Read one committed snapshot without checking it out or extracting user paths.
    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(tmp) / "snapshot.zip"
        gitpkg.git(path, "archive", "--format=zip", "-0", "-o", str(archive), commit)
        with zipfile.ZipFile(archive) as snapshot:
            index = json.loads(snapshot.read("tree.json"))
            if manifest["format_version"] == 1:
                return _read_version_1(snapshot, index)
            entries = parse_entries(index)
            for name, entry in entries.items():
                if entry.get("text"):
                    content = snapshot.read(_text_path(name))
                else:
                    digest = entry["sha256"]
                    if digest not in blobs:
                        blobs[digest] = (asset_directory(path) / digest).read_bytes()
                    content = blobs[digest]
                check_content(name, entry, content)
                files[name] = content.decode("utf-8") if entry.get("text") else content
    return FileTree(
        files,
        directories=index["directories"],
        executables=[
            name for name, entry in entries.items() if entry.get("executable")
        ],
    )


def _read_version_1(snapshot, index):
    """Version 1 kept blobs in Git and mapped each path to "text" or a digest."""
    from .file_tree import FileTree, validate_path

    files = {}
    for name, pointer in index["files"].items():
        validate_path(name)
        if pointer == "text":
            files[name] = snapshot.read(_text_path(name)).decode("utf-8")
        elif isinstance(pointer, str) and re.fullmatch("[a-f0-9]{64}", pointer):
            content = snapshot.read("blobs/" + pointer)
            if hashlib.sha256(content).hexdigest() != pointer:
                raise ValueError(f"FileTree blob hash mismatch for {name!r}")
            files[name] = content
        else:
            raise ValueError(f"Invalid FileTree pointer for {name!r}")
    return FileTree(
        files, directories=index["directories"], executables=index["executables"]
    )


class FileTreePackage(gitpkg.GitPackage):
    def __init__(self, path):
        super().__init__(path, package_suffix=".ep", object_type="FileTree")

    def pull(self, remote=None, branch=None, token=None):
        from .asset_transport import hydrate_clone

        result = super().pull(remote=remote, branch=branch, token=token)
        hydrate_clone(self.path, gitpkg.remote_url(self.path, result["remote"]))
        return result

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
    instance._asset_sources = loaded._asset_sources
    instance._directories = loaded.directories
    instance._executables = loaded.executables


class FileTreeAccessor(GitBackedInstanceAccessor):
    def _pending_path(self):
        # Under .git: packed into the .ep, never committed.
        return self._bound_worktree_path() / ".git" / "edsl-filetree-pending.json"

    def _record_pending_publication(self, uuid, server):
        """Remember the object a first push allocated, so a retry continues it."""
        self._pending_path().write_text(json.dumps({"uuid": uuid, "server": server}))
        self._pack_archive()

    def _read_pending_publication(self, client):
        from edsl.coop.exceptions import CoopServerResponseError

        path = self._pending_path()
        if not path.is_file():
            return None
        pending = json.loads(path.read_text())
        if pending.get("server") != client.url:
            return None  # Allocated on another Coop server.
        try:
            client.get_metadata(pending["uuid"])
        except CoopServerResponseError as exc:
            if exc.status_code != 404:
                raise
            path.unlink()  # Deleted on Coop: start a fresh first push.
            return None
        return pending

    def _coop_pull_if_remote_updated(self, **kwargs):
        # Opening a portable package is always local. ep pull syncs explicitly.
        return None

    def push(self, remote=None, branch=None, token=None, path=None):
        from .asset_transport import revision_assets

        if not self.path:
            self.save(path)
        if revision_assets(self._bound_worktree_path(), branch or "HEAD"):
            raise ValueError(
                "Publish FileTree assets with ep push or tree.git.coop_push()."
            )
        return super().push(remote=remote, branch=branch, token=token, path=path)

    def coop_push(self, *, path=None, **options):
        destination = self._spec.normalize_path(
            path or self.path or self._spec.default_path()
        )
        with self._write_lock(destination):
            self._save_locked(destination, sync_coop=False)
            return self._publish_locked(**options)

    def _publish_locked(
        self,
        *,
        description=None,
        alias=None,
        visibility=None,
        expected_parrot_url=None,
        force=False,
        message="",
    ):
        from edsl.coop import Coop
        from edsl.base.git_accessor import GitPushError

        client = Coop(url=expected_parrot_url)
        binding = self._read_coop_info()
        pending = None if binding else self._read_pending_publication(client)
        if pending:
            # An interrupted first push: nothing was published yet, so there
            # is no update time to check. Files Coop already has are skipped.
            receipt = client.patch(
                pending["uuid"],
                description=description,
                alias=alias,
                value=self._instance,
                visibility=visibility,
                git_repo=True,
            )
            binding = {"uuid": pending["uuid"], **dict(receipt)}
        elif binding:
            remote = self._remote_coop_info(expected_parrot_url, coop_info=binding)
            if self._coop_remote_is_newer(remote, binding):
                raise ValueError(
                    "Coop has a newer version of this FileTree than this package. "
                    "Run ep pull, then push again."
                )
            receipt = client.patch(
                binding["uuid"],
                description=description,
                alias=alias,
                value=self._instance,
                visibility=visibility,
                git_repo=True,
            )
            binding.update(dict(receipt))
        else:
            binding = dict(
                client.push(
                    self._instance,
                    description=description,
                    alias=alias,
                    visibility=visibility or "private",
                    force=force,
                    git_repo=True,
                )
            )
        # Coop's update time after this publish, for the next push's check.
        # Commit the binding with it, as other types do, so it reaches origin.
        binding.update(self._remote_coop_info(expected_parrot_url, coop_info=binding))
        self._write_coop_info(binding)
        self._pending_path().unlink(missing_ok=True)
        gitpkg.record_object_uuid(self._bound_worktree_path())
        commit_info = self._commit_package_changes(
            message or "Update Coop info for FileTree"
        )
        result = {
            "status": "ok",
            "commit": commit_info["commit"],
            "branch": commit_info["branch"],
            "coop_info": binding,
        }
        url = binding.get("git_remote_url")
        if url:
            try:
                current = self.remotes().get("origin")
                if current is None:
                    self.remote_add("origin", url)
                elif current != url:
                    raise ValueError("The existing origin points to another repository")
                result["git"] = super().push(remote="origin")
            except Exception as exc:
                raise GitPushError(result, exc) from exc
        return result

    def coop_pull(self, *, expected_parrot_url=None, message=""):
        """Fast-forward from the owner's Git repo when this package has one,
        then commit Coop's current revision if it differs, as other types do."""
        from edsl.coop import Coop

        if self.path is None:
            raise ValueError("Save this FileTree before pulling changes")
        with self._write_lock(self.path):
            saved = self.load(self.path, sync_coop=False)
            self.worktree_path = saved.git.worktree_path
            self.commit = saved.git.commit
            self.current_branch = saved.git.current_branch
            _refresh(self._instance, saved)
            binding = self._read_coop_info()
            if not binding:
                raise ValueError("This FileTree has no Coop object")
            if gitpkg.REMOTE_NAME in self.remotes():
                self.pull(remote=gitpkg.REMOTE_NAME)
                # The pull may bring a newer coop_info.json from another copy.
                binding = self._read_coop_info() or binding
            remote = self._remote_coop_info(expected_parrot_url, coop_info=binding)
            latest = Coop(url=expected_parrot_url).pull(
                binding["uuid"], expected_object_type="file_tree"
            )
            _refresh(self._instance, latest)
            binding.update(remote)
            # One commit with the new files and the refreshed binding.
            return self._save_overwriting_package(
                self.path,
                message=message or "Coop pull FileTree",
                coop_info=binding,
            )

    @staticmethod
    def _write_lock(destination):
        from filelock import FileLock

        destination.parent.mkdir(parents=True, exist_ok=True)
        return FileLock(
            str(destination.with_name(f".{destination.name}.lock")), timeout=30
        )

    def save(self, path=None, message="", *, sync_coop=True):
        destination = self._spec.normalize_path(
            path or self.path or self._spec.default_path()
        )
        with self._write_lock(destination):
            return self._save_locked(destination, message=message, sync_coop=sync_coop)

    def _save_locked(self, destination, message="", *, sync_coop):
        # Reload from disk while holding the writer lock so all saves append
        # to the latest package, including changes made by another process.
        previous = (self.path, self.worktree_path, self.commit, self.current_branch)
        try:
            if (
                self.path is None
                and self.worktree_path is not None
                and not destination.exists()
            ):
                self.path = destination
                self._pack_archive()
            self.worktree_path = None
            result = super().save(destination, message=message, sync_coop=sync_coop)
        except BaseException:
            failed_worktree = self.worktree_path
            self.path, self.worktree_path, self.commit, self.current_branch = previous
            if failed_worktree is not None and failed_worktree != self.worktree_path:
                shutil.rmtree(failed_worktree, ignore_errors=True)
            raise

        # These are accessor-owned temporary copies, not the source files or
        # the public package. Keep the old binding until the replacement saves
        # successfully, then release it even when the snapshot was unchanged.
        previous_worktree = previous[1]
        if previous_worktree is not None and previous_worktree != self.worktree_path:
            shutil.rmtree(previous_worktree, ignore_errors=True)
        return result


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
