"""Generic descriptor/accessor plumbing for Git-backed EDSL objects."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import weakref
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Type
from urllib.parse import urlsplit

from edsl.base import git_package as gitpkg


@dataclass(frozen=True)
class GitObjectSpec:
    object_type: str
    package_suffix: str
    default_name: str
    error_cls: Type[Exception]
    warning_cls: Type[Warning]
    warned_paths: set[Path]
    package_cls: Type[gitpkg.GitPackage]
    read: Callable[[Path, str], Any]
    write: Callable[[Path, Any], dict]
    refresh: Callable[[Any, Any], None]
    accessor_key: str
    default_commit_message: str
    clone_return: Callable[[Any], Any] | None = None
    # False when the package files leave out part of what Coop holds (Results
    # are written without their cache): equal files then prove nothing.
    files_hold_object: bool = True
    # True when the writer runs git commands of its own in the folder it writes
    # to, so it must only ever write into the package's own checkout.
    writer_runs_git: bool = False

    def normalize_path(self, path, *, for_load: bool = False) -> Path:
        return gitpkg.normalize_package_path(
            path, package_suffix=self.package_suffix, for_load=for_load
        )

    def default_path(self) -> Path:
        return self.normalize_path(self.default_name)

    def display_name(self, path: Path) -> str:
        name = path.name
        if name.endswith(self.package_suffix):
            return name[: -len(self.package_suffix)]
        return path.stem


# Where a package keeps Coop's time after a sync that needed no commit. It is
# inside the git folder: never tracked, pushed, pulled or cloned, but packed
# into the .ep. One record per package, whatever branch is checked out.
_COOP_SYNC_FILE = Path(".git") / "edsl" / "coop_sync.json"

# Coop metadata a person sets or that names the object. A change in one of
# these is committed to coop_info.json even when the content is the same.
_COOP_IDENTITY_KEYS = (
    "uuid",
    "alias",
    "alias_url",
    "url",
    "owner_username",
    "object_type",
    "description",
    "visibility",
)

_DEFAULT_PORTS = {"http": 80, "https": 443}


def _url_server_and_path(value: Any) -> tuple[Any, str | None]:
    """The server a URL points at, ``[scheme, host, port]`` with the host
    lower-cased and a default port left out, and its path without trailing
    slashes. A value with no host is its stripped text, with no path."""
    text = str(value).strip()
    try:
        parts = urlsplit(text)
        host, port = parts.hostname, parts.port
    except ValueError:
        return text, None
    if not host:
        return text, None
    scheme = parts.scheme.lower()
    if port == _DEFAULT_PORTS.get(scheme):
        port = None
    return [scheme, host.rstrip("."), port], parts.path.rstrip("/")


def _coop_binding(info: Mapping[str, Any]) -> dict:
    """What coop_info.json's binding fields mean, however they are spelled.

    The ``uuid`` and ``last_updated_ts`` as they are; of ``url`` and
    ``alias_url``, only the set of distinct servers they name, whichever key
    names them: a second URL on a server already named adds nothing, and
    removing it takes nothing away. The uuid names the object, so a URL's path
    counts only when it is what the object is fetched by
    (``_coop_identifier``): ``url``'s when there is no uuid, ``alias_url``'s
    when there is neither. A null time is an absent one; a uuid or URL that is
    null or empty is an absent one, as it is to ``_coop_identifier``.
    """
    binding: dict = {}
    if info.get("last_updated_ts") is not None:
        binding["last_updated_ts"] = info["last_updated_ts"]
    if info.get("uuid"):
        binding["uuid"] = info["uuid"]
    fetched_by_path = "uuid" not in binding
    servers: dict[str, Any] = {}
    for key in ("url", "alias_url"):
        if not info.get(key):
            continue
        server, path = _url_server_and_path(info[key])
        servers[json.dumps(server)] = server
        if fetched_by_path:
            if path is not None:
                binding["path"] = {key: path}
            fetched_by_path = False
    if servers:
        binding["servers"] = [servers[text] for text in sorted(servers)]
    return binding


class GitPushError(RuntimeError):
    """Coop has the object, but the git push after it failed. ``result`` is what
    ``coop_push`` returns on success, without ``git``; running it again is safe."""

    def __init__(self, result: dict, error: Exception) -> None:
        super().__init__(f"Pushed to Coop, but the git push failed: {error}")
        self.result = result


class GitBackedDescriptor:
    def __init__(self, spec_factory: Callable[[], GitObjectSpec], *, instance_accessor=None) -> None:
        self._spec_factory = spec_factory
        self._instance_accessor = instance_accessor or GitBackedInstanceAccessor

    @property
    def spec(self) -> GitObjectSpec:
        return self._spec_factory()

    def __get__(self, obj, objtype=None):
        if obj is None:
            return GitBackedClassAccessor(self.spec, objtype)
        accessor = obj.__dict__.get(self.spec.accessor_key)
        if accessor is None:
            accessor = self._instance_accessor(self.spec, obj)
            obj.__dict__[self.spec.accessor_key] = accessor
        return accessor


class _TemporaryWorktree:
    """Share one private checkout among accessors for the same revision history.

    Only adopt directories we create. Public archives, user-owned repositories
    and explicit CLI unpack requests have independent lifetimes.
    """

    def __init__(self, path: Path):
        self.path = path
        identity = path.stat()
        # Also runs at interpreter exit for live objects and reference cycles.
        weakref.finalize(
            self, self._remove, path, os.getpid(), identity.st_dev, identity.st_ino
        )

    @staticmethod
    def _remove(path, pid, device, inode):
        if os.getpid() != pid:  # A forked worker must leave its parent's copy alone.
            return
        try:
            current = path.lstat()
        except OSError:
            return
        if (current.st_dev, current.st_ino) == (device, inode):
            shutil.rmtree(path, ignore_errors=True)

    def __deepcopy__(self, memo):
        return self


class GitBackedClassAccessor:
    def __init__(self, spec: GitObjectSpec, objtype=None):
        self._spec = spec
        self._objtype = objtype

    def _open_worktree(self, path: Path, *, create=False) -> _TemporaryWorktree:
        if create and not path.exists():
            return _TemporaryWorktree(gitpkg.new_package_worktree(path))
        return _TemporaryWorktree(
            gitpkg.unpack_package_archive(
                path,
                package_suffix=self._spec.package_suffix,
                error_cls=self._spec.error_cls,
            )
        )

    def load(self, path, ref: str = "HEAD", sync_coop: bool = True):
        """Load a package at ``ref``. At HEAD with ``sync_coop``, a newer Coop
        version is fetched, and committed only when its content differs from
        the committed one; git pull and clone must load without that commit,
        or the local history would no longer fast-forward."""
        path = self._spec.normalize_path(path, for_load=True)
        gitpkg.ensure_git_available()
        worktree = self._open_worktree(path)
        worktree_path = worktree.path
        obj = self._spec.read(worktree_path, ref)
        obj.git.path = path
        obj.git._worktree = worktree
        obj.git.commit = gitpkg.resolve_commit(
            worktree_path, ref, error_cls=self._spec.error_cls
        )
        obj.git.current_branch = gitpkg.current_branch(
            worktree_path, error_cls=self._spec.error_cls
        )
        if hasattr(obj.git, "_after_load"):
            obj.git._after_load(obj)
        if sync_coop and ref == "HEAD":
            obj.git._coop_pull_if_remote_updated(
                message=f"Coop sync {self._spec.object_type}"
            )
        return obj

    def open(self, path):
        path = self._spec.normalize_path(path, for_load=True)
        worktree = self._open_worktree(path)
        worktree_path = worktree.path
        package = self._spec.package_cls(worktree_path)
        package._worktree = worktree
        package.public_path = path
        return package

    def clone(self, url: str, path, ref: str = "HEAD", token: Optional[str] = None):
        gitpkg.ensure_git_available()
        destination = gitpkg.clone_destination(
            path, package_suffix=self._spec.package_suffix
        )
        if destination.exists():
            raise self._spec.error_cls(
                ["git", "clone", url, str(destination)],
                stderr=f"Destination path already exists: {destination}",
            )
        worktree_path = gitpkg.clone_package(
            url,
            destination,
            package_suffix=self._spec.package_suffix,
            token=token,
            error_cls=self._spec.error_cls,
        )
        if worktree_path is None:
            raise self._spec.error_cls(
                ["git", "clone", gitpkg.without_credentials(url), str(destination)],
                stderr="The repo has no commits yet.",
            )
        # load() unpacks the archive into its own, independent checkout.
        shutil.rmtree(worktree_path, ignore_errors=True)
        loaded = self.load(destination.resolve(), ref=ref, sync_coop=False)
        return self._spec.clone_return(loaded) if self._spec.clone_return else loaded

    def coop_clone(
        self,
        url_or_uuid,
        path,
        *,
        expected_parrot_url: Optional[str] = None,
        message: str = "",
    ) -> Any:
        if self._objtype is None:
            raise ValueError("coop_clone must be called on a Git-backed EDSL class.")
        destination = self._spec.normalize_path(path)
        if destination.exists():
            raise self._spec.error_cls(
                ["coop", "clone", str(url_or_uuid), str(destination)],
                stderr=f"Destination path already exists: {destination}",
            )

        from edsl.coop import Coop

        coop = Coop(url=expected_parrot_url)
        coop_info = _plain_dict(coop.get_metadata(url_or_uuid))
        obj = self._objtype.pull(url_or_uuid, expected_parrot_url=expected_parrot_url)
        obj.git._save_overwriting_package(
            destination,
            message=message or f"Coop clone {self._spec.object_type}",
            coop_info=coop_info,
        )
        return obj


class GitBackedInstanceAccessor(GitBackedClassAccessor):
    def __init__(self, spec: GitObjectSpec, instance: Any) -> None:
        super().__init__(spec, type(instance))
        self._instance = instance
        self.path: Optional[Path] = None
        self._worktree: Optional[_TemporaryWorktree] = None
        self.commit: Optional[str] = None
        self.current_branch: Optional[str] = None
        # Whether the last sync inside ``save`` took the no-commit path.
        self._coop_sync_left_out_commit = False

    @property
    def worktree_path(self) -> Optional[Path]:
        """The checkout remains available while its owning object is alive."""
        return self._worktree.path if self._worktree is not None else None

    def save(self, path=None, message: str = "", *, sync_coop: bool = True, **kwargs) -> dict:
        """Commit locally, checking for newer Coop content first when sync_coop is enabled."""
        if path is None:
            path = self.path or self._spec.default_path()
        path = self._spec.normalize_path(path)
        gitpkg.ensure_git_available()
        if self.worktree_path is None or self.path != path:
            self._worktree = self._open_worktree(path, create=True)
        worktree_path = self._bound_worktree_path()
        synced_without_commit = False
        if (worktree_path / ".git").exists():
            gitpkg.ensure_clean(worktree_path, "save", error_cls=self._spec.error_cls)
            self.path = path
            self._coop_sync_left_out_commit = False
            if sync_coop:
                self._coop_pull_if_remote_updated(
                    message=f"Coop sync {self._spec.object_type}"
                )
            synced_without_commit = self._coop_sync_left_out_commit
        gitpkg.init_package(worktree_path, error_cls=self._spec.error_cls)

        extra_info = self._spec.write(worktree_path, self._instance, **kwargs)
        for key, value in extra_info.items():
            if key.isidentifier():
                setattr(self, key, value)
        gitpkg.git(
            worktree_path, "add", "-A", "--", ".", error_cls=self._spec.error_cls
        )
        if (
            synced_without_commit
            and not kwargs
            and gitpkg.has_staged_changes(worktree_path)
            and self._committed_object_equals(self._instance)
        ):
            # The sync just above made no commit and put Coop's object in
            # memory. What is staged is only what that comparison leaves out
            # (another EDSL version's edsl_version): as on main, where the sync
            # commit carried it, nothing is committed under the user's message.
            gitpkg.git(
                worktree_path, "reset", "--hard", "HEAD", error_cls=self._spec.error_cls
            )
        if not gitpkg.has_staged_changes(worktree_path):
            commit = gitpkg.head_commit(worktree_path, error_cls=self._spec.error_cls)
            self.path = path
            self.commit = commit
            self.current_branch = gitpkg.current_branch(
                worktree_path, error_cls=self._spec.error_cls
            )
            gitpkg.pack_package_archive(
                worktree_path, path, package_suffix=self._spec.package_suffix
            )
            for key, value in extra_info.items():
                if key.isidentifier():
                    setattr(self, key, value)
            return {
                "status": "unchanged",
                "path": str(path),
                "commit": commit,
                "branch": self.current_branch,
                "message": "no changes",
                **extra_info,
            }

        commit_message = message or self._spec.default_commit_message
        gitpkg.git(
            worktree_path,
            "-c",
            "user.name=EDSL",
            "-c",
            "user.email=edsl@example.invalid",
            "commit",
            "-m",
            commit_message,
            error_cls=self._spec.error_cls,
        )
        commit = gitpkg.head_commit(worktree_path, error_cls=self._spec.error_cls)
        self.path = path
        self.commit = commit
        self.current_branch = gitpkg.current_branch(
            worktree_path, error_cls=self._spec.error_cls
        )
        gitpkg.pack_package_archive(
            worktree_path, path, package_suffix=self._spec.package_suffix
        )
        for key, value in extra_info.items():
            if key.isidentifier():
                setattr(self, key, value)
        return {
            "status": "ok",
            "path": str(path),
            "commit": commit,
            "branch": self.current_branch,
            "message": commit_message,
            **extra_info,
        }

    def _after_load(self, obj) -> None:
        pass

    def log(self) -> list[dict]:
        return self._bound_package().log()

    def history(self) -> list[dict]:
        return self.log()

    def branches(self) -> list[str]:
        return self._bound_package().branches()

    def branch(self, name: str) -> None:
        self._bound_package().branch(name)
        self.current_branch = gitpkg.current_branch(
            self._bound_worktree_path(), error_cls=self._spec.error_cls
        )
        self._pack_archive()

    def checkout(self, ref: str) -> None:
        self._bound_package().checkout(ref)
        self.current_branch = gitpkg.current_branch(
            self._bound_worktree_path(), error_cls=self._spec.error_cls
        )
        self.commit = gitpkg.head_commit(
            self._bound_worktree_path(), error_cls=self._spec.error_cls
        )
        self._pack_archive()

    def switch(self, name: str) -> None:
        self._bound_package().switch(name)
        loaded = self._load_from_worktree()
        self._spec.refresh(self._instance, loaded)
        self._copy_loaded_accessor_state(loaded)
        self.current_branch = gitpkg.current_branch(
            self._bound_worktree_path(), error_cls=self._spec.error_cls
        )
        self.commit = gitpkg.head_commit(
            self._bound_worktree_path(), error_cls=self._spec.error_cls
        )
        self._pack_archive()

    def merge(
        self,
        ref: str,
        *,
        message: Optional[str] = None,
        no_ff: bool = False,
    ) -> dict:
        info = self._bound_package().merge(
            ref,
            message=message,
            no_ff=no_ff,
        )
        if info["status"] != "conflict":
            loaded = self._load_from_worktree()
            self._spec.refresh(self._instance, loaded)
            self._copy_loaded_accessor_state(loaded)
            self.commit = info["commit"]
            self.current_branch = info["branch"]
            self._pack_archive()
        if self.path is not None:
            info["path"] = str(self.path)
        return info

    def restore(self, ref: str = "HEAD") -> dict:
        loaded = self._load_from_worktree(ref=ref)
        self._spec.refresh(self._instance, loaded)
        self._copy_loaded_accessor_state(loaded)
        self.commit = loaded.git.commit
        self.current_branch = gitpkg.current_branch(
            self._bound_worktree_path(), error_cls=self._spec.error_cls
        )
        return {
            "status": "ok",
            "path": str(self.path),
            "ref": ref,
            "commit": self.commit,
            "message": f"restored {self._spec.object_type} from {ref}",
        }

    def diff(self, *refs: str) -> str:
        return self._bound_package().diff(*refs)

    def tags(self) -> list[str]:
        return self._bound_package().tags()

    def tag(self, name: str, message: Optional[str] = None) -> dict:
        info = self._bound_package().tag(name, message=message)
        self._pack_archive()
        if self.path is not None:
            info["path"] = str(self.path)
        return info

    def status(self) -> dict:
        return self._bound_package().status()

    def remotes(self) -> dict[str, str]:
        return self._bound_package().remotes()

    def remote_add(self, name: str, url: str) -> dict:
        info = self._bound_package().remote_add(name, url)
        self._pack_archive()
        return info

    def remote_remove(self, name: str) -> dict:
        info = self._bound_package().remote_remove(name)
        self._pack_archive()
        return info

    def remote_set_url(self, name: str, url: str) -> dict:
        info = self._bound_package().remote_set_url(name, url)
        self._pack_archive()
        return info

    def fetch(
        self,
        remote: Optional[str] = None,
        branch: Optional[str] = None,
        token: Optional[str] = None,
    ) -> dict:
        info = self._bound_package().fetch(remote=remote, branch=branch, token=token)
        self._pack_archive()
        if self.path is not None:
            info["path"] = str(self.path)
        return info

    def validate(self) -> dict:
        return self._bound_package().validate()

    def ignore_in_parent(self) -> dict:
        if self.path is None:
            raise ValueError(
                f"This {self._spec.object_type} is not bound to a git package path."
            )
        outer_repo = gitpkg.outer_git_repo(self.path)
        if outer_repo is None:
            raise ValueError("This EDSL package is not inside another Git repo.")

        pattern = self.path.resolve().relative_to(outer_repo).as_posix()
        gitignore = outer_repo / ".gitignore"
        existing = gitignore.read_text().splitlines() if gitignore.exists() else []
        if pattern in existing:
            return {
                "status": "unchanged",
                "gitignore": str(gitignore),
                "pattern": pattern,
            }

        with gitignore.open("a") as f:
            if existing and existing[-1] != "":
                f.write("\n")
            f.write(pattern + "\n")
        return {"status": "ok", "gitignore": str(gitignore), "pattern": pattern}

    def push(
        self,
        remote: Optional[str] = None,
        branch: Optional[str] = None,
        token: Optional[str] = None,
        path=None,
    ) -> dict:
        """Push the package's history. With no remote, that is its ``obj-<uuid>``
        repo on the Expected Parrot git host, which needs the package's Coop
        object first (see ``coop_push``)."""
        if self.path is None:
            self.save(path or self._spec.default_path())
        info = self._bound_package().push(remote=remote, branch=branch, token=token)
        self.commit = info["commit"]
        self.current_branch = info["branch"]
        self._pack_archive()
        if self.path is not None:
            info["path"] = str(self.path)
        return info

    def coop_push(
        self,
        *,
        description: Optional[str] = None,
        alias: Optional[str] = None,
        visibility: Optional[str] = None,
        expected_parrot_url: Optional[str] = None,
        force: bool = False,
        path=None,
        message: str = "",
    ) -> dict:
        """Push to Coop, then the package's history to its ``obj-<uuid>`` repo.

        The push or patch says the object is an ``.ep`` package (``git_repo``),
        so Coop returns the repo's ``git_remote_url``, creating the repo the
        first time. Coop picks the object's uuid on the first push; the package
        records it as ``object_uuid``. Coop info, the uuid and the repo's
        ``remote_url`` go in one commit, which the git push carries. When Coop
        returns no repo URL (no git host), only Coop is pushed. Raises
        ``GitPushError`` if Coop took the object but the git push failed.
        """
        if self.path is None:
            self.save(path or self._spec.default_path())
        else:
            self.save(message=message or self._spec.default_commit_message)
        worktree_path = self._bound_worktree_path()

        coop_info = self._read_coop_info()
        if coop_info is None:
            from edsl.coop.suggested_alias import suggested_alias

            info = self._instance.push(
                description=description,
                alias=suggested_alias(Path(self.path).stem) if alias is None else alias,
                visibility="private" if visibility is None else visibility,
                expected_parrot_url=expected_parrot_url,
                force=force,
                git_repo=True,
            )
            coop_info = _plain_dict(info)
            coop_info.update(
                self._remote_coop_info(expected_parrot_url, coop_info=coop_info)
            )
        else:
            from edsl.coop import Coop

            identifier = self._coop_identifier(coop_info)
            patch_info = Coop(url=expected_parrot_url).patch(
                url_or_uuid=identifier,
                description=description,
                alias=alias,
                value=self._instance,
                visibility=visibility,
                git_repo=True,
            )
            coop_info.update(_plain_dict(patch_info))
            coop_info.update(
                self._remote_coop_info(expected_parrot_url, coop_info=coop_info)
            )

        self._write_coop_info(coop_info)
        push_git = False
        git_error = None
        if gitpkg.record_object_uuid(worktree_path) is not None:
            try:
                push_git = (
                    gitpkg.record_object_remote(
                        worktree_path, error_cls=self._spec.error_cls
                    )
                    is not None
                )
            except Exception as exc:
                git_error = exc
        commit_info = self._commit_package_changes(
            message or f"Update Coop info for {self._spec.object_type}"
        )
        result = {"status": "ok", "coop_info": coop_info, **commit_info}
        if push_git and git_error is None:
            try:
                result["git"] = self.push(remote=gitpkg.REMOTE_NAME)
            except Exception as exc:
                git_error = exc
        if git_error is not None:
            raise GitPushError(result, git_error) from git_error
        return result

    def coop_pull(
        self,
        *,
        expected_parrot_url: Optional[str] = None,
        message: str = "",
    ) -> dict:
        coop_info = self._read_coop_info()
        if coop_info is None:
            raise ValueError(
                f"No coop_info.json found for this {self._spec.object_type} package."
            )
        identifier = self._coop_identifier(coop_info)
        coop_info.update(
            self._remote_coop_info(expected_parrot_url, coop_info=coop_info)
        )
        loaded = type(self._instance).pull(
            identifier, expected_parrot_url=expected_parrot_url
        )
        self._spec.refresh(self._instance, loaded)
        return self._save_overwriting_package(
            self.path,
            message=message or f"Coop pull {self._spec.object_type}",
            coop_info=coop_info,
        )

    def pull(
        self,
        remote: Optional[str] = None,
        branch: Optional[str] = None,
        token: Optional[str] = None,
    ) -> dict:
        info = self._bound_package().pull(remote=remote, branch=branch, token=token)
        loaded = self._load_from_worktree()
        self._spec.refresh(self._instance, loaded)
        self._copy_loaded_accessor_state(loaded)
        self.commit = info["commit"]
        self.current_branch = info["branch"]
        self._pack_archive()
        if self.path is not None:
            info["path"] = str(self.path)
        return info

    def _bound_package(self):
        package = self._spec.package_cls(self._bound_worktree_path())
        package._worktree = self._worktree
        if self.path is not None:
            package.display_name = self._spec.display_name(self.path)
        return package

    def _load_from_worktree(self, ref: str = "HEAD"):
        worktree_path = self._bound_worktree_path()
        loaded = self._spec.read(worktree_path, ref)
        loaded.git.path = self.path
        loaded.git._worktree = self._worktree
        loaded.git.commit = gitpkg.resolve_commit(
            worktree_path, ref, error_cls=self._spec.error_cls
        )
        loaded.git.current_branch = gitpkg.current_branch(
            worktree_path, error_cls=self._spec.error_cls
        )
        return loaded

    def _bound_worktree_path(self) -> Path:
        if self.worktree_path is None:
            raise ValueError(
                f"This {self._spec.object_type} is not bound to a git package path."
            )
        return self.worktree_path

    def _pack_archive(self) -> None:
        if self.path is None:
            raise ValueError(
                f"This {self._spec.object_type} is not bound to a git package path."
            )
        gitpkg.pack_package_archive(
            self._bound_worktree_path(),
            self.path,
            package_suffix=self._spec.package_suffix,
        )

    def _coop_info_path(self) -> Path:
        if self.path is None:
            raise ValueError(
                f"This {self._spec.object_type} is not bound to a git package path."
            )
        return self._bound_worktree_path() / "coop_info.json"

    def _read_coop_info(self) -> dict | None:
        info_path = self._coop_info_path()
        if not info_path.exists():
            return None
        return json.loads(info_path.read_text(encoding="utf-8"))

    def _write_coop_info(self, coop_info: Mapping[str, Any]) -> None:
        """Every EDSL write of coop_info.json goes through here, and each one
        drops the recorded sync time: the new file carries the time that
        counts. The record's SHA-256 would not notice a rewrite that comes out
        byte for byte the same."""
        info_path = self._coop_info_path()
        sync_file = self._bound_worktree_path() / _COOP_SYNC_FILE
        # Only a file can be a record (a directory there is never read as one).
        if sync_file.is_symlink() or sync_file.is_file():
            try:
                sync_file.unlink()
            except OSError:
                # Not removable: a record that holds no time does not count.
                # If this fails too, coop_info.json is not written.
                sync_file.write_text("{}\n", encoding="utf-8")
        info_path.write_text(
            json.dumps(dict(coop_info), indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )

    def _coop_identifier(self, coop_info: Mapping[str, Any]) -> str:
        identifier = (
            coop_info.get("uuid") or coop_info.get("url") or coop_info.get("alias_url")
        )
        if not identifier:
            raise ValueError("coop_info.json must contain a uuid, url, or alias_url.")
        return str(identifier)

    def _remote_coop_info(
        self,
        expected_parrot_url: Optional[str] = None,
        *,
        coop_info: Optional[Mapping[str, Any]] = None,
    ) -> dict:
        from edsl.coop import Coop

        coop_info = coop_info or self._read_coop_info()
        if coop_info is None:
            return {}
        return _plain_dict(
            Coop(url=expected_parrot_url).get_metadata(self._coop_identifier(coop_info))
        )

    def _coop_remote_is_newer(
        self, remote_info: Mapping[str, Any], local_info: Mapping[str, Any]
    ) -> bool:
        remote_updated = remote_info.get("last_updated_ts")
        if remote_updated is None:
            return False
        return remote_updated != local_info.get("last_updated_ts")

    def _coop_pull_if_remote_updated(
        self,
        *,
        expected_parrot_url: Optional[str] = None,
        message: str = "",
    ) -> dict | None:
        """Copy in and commit Coop's object when Coop's time has moved.

        When the object committed at HEAD already equals Coop's (git brought
        the edit), no commit is made: Coop's time goes in ``_COOP_SYNC_FILE``
        and the checkout is left alone. A commit that held only the new time
        would stop the next pull from fast-forwarding. The in-memory object is
        replaced with Coop's either way.
        """
        coop_info = self._read_coop_info()
        if coop_info is None:
            return None
        remote_info = self._remote_coop_info(
            expected_parrot_url=expected_parrot_url,
            coop_info=coop_info,
        )
        # One last-synced time, as on main: the recorded one when it counts,
        # which replaces the older time in coop_info.json; else that time.
        synced = self._read_coop_sync_time()
        last_synced = coop_info if synced is None else {"last_updated_ts": synced}
        if not self._coop_remote_is_newer(remote_info, last_synced):
            return None
        remote_updated = remote_info.get("last_updated_ts")
        merged_info = {**coop_info, **remote_info}
        identifier = self._coop_identifier(merged_info)
        loaded = type(self._instance).pull(
            identifier, expected_parrot_url=expected_parrot_url
        )
        if (
            isinstance(remote_updated, str)
            and not any(
                key in remote_info and remote_info[key] != coop_info.get(key)
                for key in _COOP_IDENTITY_KEYS
            )
            and self._checkout_is_clean()
            and self._committed_object_equals(loaded, merged_info)
            and self._record_coop_sync_time(remote_updated)
        ):
            # As on main, the in-memory object becomes Coop's: it may be a
            # stale copy that shares this checkout. Only the commit is left out.
            self._spec.refresh(self._instance, loaded)
            self._coop_sync_left_out_commit = True
            return None
        self._spec.refresh(self._instance, loaded)
        # This commit carries the time; writing coop_info.json drops the record.
        return self._save_overwriting_package(
            self.path,
            message=message or f"Coop sync {self._spec.object_type}",
            coop_info=merged_info,
        )

    def _checkout_is_clean(self) -> bool:
        """Whether the real checkout has nothing to commit, as ``ensure_clean``
        asks it. A sync commit stages whatever the checkout holds, so it leaves
        a dirty one clean (a file committed as executable loses that bit when
        the .ep is unzipped); the comparison never looks at the real checkout,
        so a dirty one takes the commit. Status trusts the index that came in
        the .ep, which may mark an altered file assume-unchanged or
        skip-worktree, so the files must also equal HEAD by the fresh-index
        check ``ep validate`` uses. Untracked files are listed whatever the
        user's ``status.showUntrackedFiles`` says, and so are ignored ones (as
        by ``.git/info/exclude``): a sync commit removes one the writer does
        not write. Any failure answers False."""
        try:
            worktree_path = self._bound_worktree_path()
            return not gitpkg.status_lines(
                worktree_path,
                error_cls=self._spec.error_cls,
                untracked_all=True,
                ignored=True,
            ) and not gitpkg.archived_content_changes(
                worktree_path, gitpkg.head_commit(worktree_path)
            )
        except Exception:
            return False

    def _committed_object_equals(
        self, other, coop_info: Optional[Mapping[str, Any]] = None
    ) -> bool:
        """Whether a sync commit of ``other`` would hold nothing but the time.

        Git answers, so staging applies line endings and attributes as it would
        for that commit. The files committed at HEAD are checked out, through a
        temporary index, into a scratch folder with the package's directory
        name (a writer may put that name in a file); ``other`` is written over
        them as a sync writes it into the checkout, then ``coop_info`` (the
        package's info merged with Coop's) and, from it, the manifest's
        ``object_uuid``, which a sync repairs; everything is staged in the
        temporary index, which is compared with HEAD. ``coop_info.json``, a
        generated ``README.md`` (it names the checkout's directory, new on
        every unpack) and the manifest's ``edsl_version``, when both manifests
        have one, do not count.

        The package is only read: its index, checkout, HEAD and refs are not
        touched, and new objects go to the scratch folder. Every git command
        names the package's git folder, so none looks for an enclosing
        repository. Any failure answers False.
        """
        if not self._spec.files_hold_object or self._spec.writer_runs_git:
            return False
        try:
            worktree_path = self._bound_worktree_path()
            git_dir = (worktree_path / ".git").resolve(strict=True)
            with tempfile.TemporaryDirectory(prefix="edsl-coop-compare-") as scratch:
                scratch_path = Path(scratch).resolve()
                package = scratch_path / "package" / worktree_path.name
                package.mkdir(parents=True)
                (scratch_path / "objects").mkdir()
                env = {
                    "GIT_DIR": str(git_dir),
                    "GIT_WORK_TREE": str(package),
                    "GIT_INDEX_FILE": str(scratch_path / "index"),
                    "GIT_OBJECT_DIRECTORY": str(scratch_path / "objects"),
                    "GIT_ALTERNATE_OBJECT_DIRECTORIES": str(git_dir / "objects"),
                }

                def git(*args: str) -> str:
                    return gitpkg.run_git(
                        ["git", "-C", str(package), *args],
                        error_cls=self._spec.error_cls,
                        env=env,
                    ).stdout

                # Only regular files: a committed symlink must never be written
                # through, and a submodule entry is not a file at all.
                for entry in git("ls-tree", "-r", "-z", "HEAD").split("\0"):
                    if entry and entry.split(" ", 1)[0] not in ("100644", "100755"):
                        return False
                git("read-tree", "HEAD")
                git("checkout-index", "-a")
                self._spec.write(package, other)
                # As the sync commit does next: a manifest object_uuid that
                # disagrees with Coop's uuid is repaired, and so is a difference.
                if coop_info is not None:
                    (package / "coop_info.json").write_text(
                        json.dumps(dict(coop_info), indent=2, sort_keys=True) + "\n",
                        encoding="utf-8",
                    )
                gitpkg.record_object_uuid(package)
                git("add", "-A", "-f", "--", ".")
                changed = git(
                    "diff-index", "--cached", "--no-renames", "--name-only", "-z", "HEAD"
                )
                for path in changed.split("\0"):
                    if path in ("", "coop_info.json", "README.md"):
                        continue
                    if path == "manifest.json":
                        committed, written = (
                            json.loads(git("show", f"{ref}:manifest.json"))
                            for ref in ("HEAD", "")
                        )
                        # A manifest that lacks the field is repaired by a
                        # sync commit, so only two values are left out.
                        if "edsl_version" in committed and "edsl_version" in written:
                            del committed["edsl_version"], written["edsl_version"]
                        # Compared as JSON text: Python's == would call
                        # true and 1 the same.
                        if json.dumps(committed, sort_keys=True) == json.dumps(
                            written, sort_keys=True
                        ):
                            continue
                    return False
                return True
        except Exception:
            return False

    def _coop_info_sha256(self) -> str:
        """SHA-256 of what binds coop_info.json to a Coop object and its
        tracked time (``_coop_binding``), as canonical JSON text: neither
        reformatting the file, nor changing another field (``git_remote_url``),
        nor spelling a URL another way (a trailing slash) changes it. A key
        that is null is a key that is absent: Coop gives ``"alias_url": null``
        for an object with no alias. Of the file's bytes if it is not a JSON
        object."""
        data = self._coop_info_path().read_bytes()
        try:
            info = json.loads(data)
            if isinstance(info, dict):
                data = json.dumps(
                    _coop_binding(info),
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode("utf-8")
        except ValueError:
            pass
        return hashlib.sha256(data).hexdigest()

    def _read_coop_sync_time(self) -> str | None:
        """Coop's time at the last sync that needed no commit, if recorded
        against exactly the coop_info.json now in the checkout. The file comes
        with the package, so it is only ever compared for equality."""
        try:
            record = json.loads(
                (self._bound_worktree_path() / _COOP_SYNC_FILE).read_text(
                    encoding="utf-8"
                )
            )
            value = record["last_updated_ts"]
            if (
                isinstance(value, str)
                and isinstance(record["coop_info_sha256"], str)
                and record["coop_info_sha256"] == self._coop_info_sha256()
            ):
                return value
        except Exception:
            pass
        return None

    def _record_coop_sync_time(self, last_updated_ts: str) -> bool:
        """Store Coop's time, exactly as Coop returned it, beside the SHA-256
        of the checkout's coop_info.json, and repack the archive. False when
        it could not be stored."""
        try:
            sync_file = self._bound_worktree_path() / _COOP_SYNC_FILE
            sync_file.parent.mkdir(parents=True, exist_ok=True)
            sync_file.write_text(
                json.dumps(
                    {
                        "last_updated_ts": last_updated_ts,
                        "coop_info_sha256": self._coop_info_sha256(),
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            self._pack_archive()
        except Exception:
            return False
        return True

    def _write_coop_info_and_commit(
        self, coop_info: Mapping[str, Any], *, message: str
    ) -> dict:
        self._write_coop_info(coop_info)
        return self._commit_package_changes(message)

    def _save_overwriting_package(
        self,
        path,
        *,
        message: str,
        coop_info: Optional[Mapping[str, Any]] = None,
    ) -> dict:
        path = self._spec.normalize_path(path)
        gitpkg.ensure_git_available()
        if self.worktree_path is None or self.path != path:
            self._worktree = self._open_worktree(path, create=True)
        worktree_path = self._bound_worktree_path()
        gitpkg.init_package(worktree_path, error_cls=self._spec.error_cls)
        extra_info = self._spec.write(worktree_path, self._instance)
        self.path = path
        if coop_info is not None:
            self._write_coop_info(coop_info)
        gitpkg.record_object_uuid(worktree_path)
        for key, value in extra_info.items():
            if key.isidentifier():
                setattr(self, key, value)
        return {**self._commit_package_changes(message), **extra_info}

    def _commit_package_changes(self, message: str) -> dict:
        if self.path is None:
            raise ValueError(
                f"This {self._spec.object_type} is not bound to a git package path."
            )
        worktree_path = self._bound_worktree_path()
        gitpkg.git(
            worktree_path, "add", "-A", "--", ".", error_cls=self._spec.error_cls
        )
        if not gitpkg.has_staged_changes(worktree_path):
            commit = gitpkg.head_commit(worktree_path, error_cls=self._spec.error_cls)
            self.commit = commit
            self.current_branch = gitpkg.current_branch(
                worktree_path, error_cls=self._spec.error_cls
            )
            self._pack_archive()
            return {
                "status": "unchanged",
                "path": str(self.path),
                "commit": commit,
                "branch": self.current_branch,
                "message": "no changes",
            }

        gitpkg.git(
            worktree_path,
            "-c",
            "user.name=EDSL",
            "-c",
            "user.email=edsl@example.invalid",
            "commit",
            "-m",
            message,
            error_cls=self._spec.error_cls,
        )
        commit = gitpkg.head_commit(worktree_path, error_cls=self._spec.error_cls)
        self.commit = commit
        self.current_branch = gitpkg.current_branch(
            worktree_path, error_cls=self._spec.error_cls
        )
        self._pack_archive()
        return {
            "status": "ok",
            "path": str(self.path),
            "commit": commit,
            "branch": self.current_branch,
            "message": message,
        }

    def _copy_loaded_accessor_state(self, loaded) -> None:
        loaded_accessor = loaded.git
        for key, value in vars(loaded_accessor).items():
            if key.startswith("_") or key in {
                "path",
                "worktree_path",
                "commit",
                "current_branch",
            }:
                continue
            setattr(self, key, value)


def _plain_dict(value: Any) -> dict:
    if isinstance(value, Mapping):
        return dict(value)
    if hasattr(value, "data") and isinstance(value.data, Mapping):
        return dict(value.data)
    if hasattr(value, "to_dict"):
        return dict(value.to_dict())
    return dict(value)
