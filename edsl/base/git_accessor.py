"""Generic descriptor/accessor plumbing for Git-backed EDSL objects."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import weakref
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Type

from edsl.base import git_catch_up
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


# Where a package keeps the Coop time of a sync that needed no commit. It is
# inside the git folder, so it is never tracked, pushed, pulled or cloned, and
# it travels inside the ``.ep``. Beside the time it holds the SHA-256 of the
# checkout's ``coop_info.json`` when the time was recorded; the record counts
# only while that file has the same bytes.
COOP_SYNC_FILE = Path(".git") / "edsl" / "coop_sync.json"

# Types whose package files hold everything Coop holds for the object, and
# whose writer only writes files, so it can run in a scratch folder. Others (a
# Results package is written without its cache; a ResearchAgentSession writer
# runs git in its target folder) always take the committing path.
_TYPES_WHOLE_IN_PACKAGE = frozenset(
    {"Survey", "AgentList", "ScenarioList", "ModelList", "Jobs"}
)

# Coop metadata a person sets. A difference here is committed to
# ``coop_info.json`` even when the content is the same; times and versions
# that Coop moves on its own are not.
_COOP_KEYS_A_PERSON_SETS = (
    "uuid",
    "alias",
    "alias_url",
    "url",
    "owner_username",
    "object_type",
    "description",
    "visibility",
)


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
        version is brought in: through the shared git repo for a survey that
        has one (see ``git_catch_up``), otherwise by committing it here."""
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
        obj.git._remember()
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
        # The checkout's HEAD and this object's content when they last agreed.
        self._seen: Optional[tuple[str, str]] = None

    @property
    def path(self) -> Optional[Path]:
        """The object's file as it was given, or in full once that name leads to
        another file, after a change of folder."""
        if self._path is None or _full_path(self._path) == self._file:
            return self._path
        return self._file

    @path.setter
    def path(self, path: Optional[Path]) -> None:
        self._path = path
        self._file = None if path is None else _full_path(path)

    @property
    def worktree_path(self) -> Optional[Path]:
        """The checkout remains available while its owning object is alive."""
        return self._worktree.path if self._worktree is not None else None

    def save(self, path=None, message: str = "", *, sync_coop: bool = True, **kwargs) -> dict:
        """Commit the object locally. With ``sync_coop``, newer Coop content is
        brought in first, except for a survey with a shared git repo, whose save
        makes no request (see ``git_catch_up``)."""
        if path is None:
            path = self.path or self._spec.default_path()
        path = self._spec.normalize_path(path)
        gitpkg.ensure_git_available()
        self._bind(path)
        worktree_path = self._bound_worktree_path()
        if (worktree_path / ".git").exists():
            gitpkg.ensure_clean(worktree_path, "save", error_cls=self._spec.error_cls)
            if git_catch_up.is_covered(self):
                self._refresh_if_stale()
                with git_catch_up.all_or_nothing(self):
                    info = self._save_instance(path, message, **kwargs)
                self._remember()
                return info
            if sync_coop:
                self._coop_pull_if_remote_updated(
                    message=f"Coop sync {self._spec.object_type}"
                )
        info = self._save_instance(path, message, **kwargs)
        self._remember()
        return info

    def _bind(self, path: Path) -> None:
        """Use the checkout of ``path``: the one this object has if it is the same
        file, however its path is spelled."""
        if self.worktree_path is None or self._file != _full_path(path):
            self._worktree = self._open_worktree(path, create=True)
            self._seen = None
        self.path = path

    def _save_instance(self, path: Path, message: str, **kwargs) -> dict:
        worktree_path = self._bound_worktree_path()
        gitpkg.init_package(worktree_path, error_cls=self._spec.error_cls)

        extra_info = self._spec.write(worktree_path, self._instance, **kwargs)
        for key, value in extra_info.items():
            if key.isidentifier():
                setattr(self, key, value)
        self._stage(worktree_path)
        if not gitpkg.has_staged_changes(worktree_path):
            commit = gitpkg.head_commit(worktree_path, error_cls=self._spec.error_cls)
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

    def _stage(self, worktree_path: Path) -> None:
        """Stage the checkout. No ignore rule may leave out a file of a survey
        with a shared git repo; files kept beside those stay ignored."""
        gitpkg.git(
            worktree_path, "add", "-A", "--", ".", error_cls=self._spec.error_cls
        )
        if git_catch_up.is_covered(self):
            from edsl.surveys.survey_git import _own_files

            gitpkg.git(worktree_path, "add", "-f", "--", *_own_files(worktree_path))

    def _after_load(self, obj) -> None:
        pass

    def _content(self) -> str:
        """SHA-256 of the whole serialized object; ``==`` ignores a name."""
        content = self._instance.to_dict(add_edsl_version=False)
        return hashlib.sha256(
            json.dumps(content, sort_keys=True, default=str).encode()
        ).hexdigest()

    def _head(self) -> str:
        return gitpkg.head_commit(
            self._bound_worktree_path(), error_cls=self._spec.error_cls
        )

    def _remember(self) -> None:
        """Note that this object goes with the checkout's HEAD. Only surveys
        need it: they alone are saved without asking Coop."""
        if self._spec.object_type == "Survey":
            self._seen = (self._head(), self._content())

    def _edited(self) -> bool:
        """Whether the object in memory has changes that were not saved."""
        return self._seen is not None and self._content() != self._seen[1]

    def _is_stale(self) -> bool:
        """Whether another object that shares the checkout moved its HEAD."""
        return self._seen is not None and self._head() != self._seen[0]

    @contextmanager
    def _own_action(self):
        """A commit of this object's own that leaves its content alone."""
        stale = self._seen is None or self._is_stale()
        yield
        if not stale:
            self._seen = (self._head(), self._seen[1])

    def _refresh_if_stale(self) -> None:
        """Saving a stale object would undo what moved the checkout."""
        if not self._is_stale():
            return
        if self._edited():
            raise ValueError(
                f"{self.path} has moved on since this {self._spec.object_type} was "
                "loaded: another object that shares it saved or pulled. Saving would "
                "undo that change, so nothing was saved. Keep this version with "
                ".git.save('<another name>.ep'), load the package again and make your "
                "change there."
            )
        loaded = self._load_from_worktree()
        self._spec.refresh(self._instance, loaded)
        self._copy_loaded_accessor_state(loaded)
        self.commit = loaded.git.commit
        self.current_branch = loaded.git.current_branch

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
        with self._own_action():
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
        with self._own_action():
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
        A survey that already has that repo goes the other way round: git first,
        then Coop, with no commit after the save (``git_catch_up.push``).

        The push or patch says the object is an ``.ep`` package (``git_repo``),
        so Coop returns the repo's ``git_remote_url``, creating the repo the
        first time. Coop picks the object's uuid on the first push; the package
        records it as ``object_uuid``. Coop info, the uuid and the repo's
        ``remote_url`` go in one commit, which the git push carries. When Coop
        returns no repo URL (no git host), only Coop is pushed. Raises
        ``GitPushError`` if Coop took the object but the git push failed.
        """
        if self.path is None:
            saved = self.save(path or self._spec.default_path())
        else:
            saved = self.save(message=message or self._spec.default_commit_message)
        try:
            return git_catch_up.push(
                self,
                saved,
                {"description": description, "alias": alias, "visibility": visibility},
                expected_parrot_url=expected_parrot_url,
            )
        except git_catch_up.OtherAddress:
            self._coop_pull_if_remote_updated(expected_parrot_url=expected_parrot_url)
        except git_catch_up.NotCovered:
            pass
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
        try:
            return git_catch_up.sync(
                self, pull=True, expected_parrot_url=expected_parrot_url
            )
        except git_catch_up.NotCovered:
            pass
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
        self._coop_info_path().write_text(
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
        """Bring in Coop's version when its time differs from the recorded one.

        When writing Coop's object over what is committed at HEAD would change
        nothing (a git pull brought the edit), no commit is made: a commit
        holding only the new time would make the next git pull diverge. The
        time goes in ``COOP_SYNC_FILE`` instead, one record per package.

        A survey with a shared git repo gets no such commit at all.
        """
        try:
            return git_catch_up.sync(self, expected_parrot_url=expected_parrot_url)
        except git_catch_up.NotCovered:
            pass
        coop_info = self._read_coop_info()
        if coop_info is None:
            return None
        remote_info = self._remote_coop_info(
            expected_parrot_url=expected_parrot_url,
            coop_info=coop_info,
        )
        remote_updated = remote_info.get("last_updated_ts")
        if remote_updated is None:
            return None
        if remote_updated == self._last_synced_time(coop_info):
            return None
        local_info = dict(coop_info)
        coop_info.update(remote_info)
        identifier = self._coop_identifier(coop_info)
        loaded = type(self._instance).pull(
            identifier, expected_parrot_url=expected_parrot_url
        )
        if (
            isinstance(remote_updated, str)
            and not any(
                key in remote_info and remote_info[key] != local_info.get(key)
                for key in _COOP_KEYS_A_PERSON_SETS
            )
            # The comparison looks at HEAD. A checkout that is dirty for a
            # reason of its own takes main's path, whose commit cleans it.
            and not gitpkg.status_lines(
                self._bound_worktree_path(), error_cls=self._spec.error_cls
            )
            and self._coop_object_changes_nothing(loaded)
            and self._record_coop_sync_time(remote_updated)
        ):
            # As on main, the object in memory becomes Coop's; only the
            # commit is left out.
            self._spec.refresh(self._instance, loaded)
            self._remember()
            worktree_path = self._bound_worktree_path()
            return {
                "status": "unchanged",
                "path": str(self.path),
                "commit": gitpkg.head_commit(
                    worktree_path, error_cls=self._spec.error_cls
                ),
                "branch": gitpkg.current_branch(
                    worktree_path, error_cls=self._spec.error_cls
                ),
                "message": "no changes",
            }
        self._spec.refresh(self._instance, loaded)
        return self._save_overwriting_package(
            self.path,
            message=message or f"Coop sync {self._spec.object_type}",
            coop_info=coop_info,
        )

    def _last_synced_time(self, coop_info: Mapping[str, Any]) -> Any:
        """One last-synced time: a record that counts replaces the tracked time,
        which is then the time of an older sync."""
        last_synced = None
        if self._spec.object_type in _TYPES_WHOLE_IN_PACKAGE:
            last_synced = self._read_coop_sync_time()
        if last_synced is None:
            last_synced = coop_info.get("last_updated_ts")
        return last_synced

    def _read_coop_sync_time(self) -> str | None:
        """The recorded time, or None. The file is data from a package that may
        not be trusted: only JSON strings are accepted, for equality checks.

        The record counts only for the ``coop_info.json`` it was recorded
        against: once that file's bytes differ (a Coop pull from another
        server, a git pull that brought another copy's push), it is ignored.
        """
        try:
            record = json.loads(
                (self._bound_worktree_path() / COOP_SYNC_FILE).read_text(
                    encoding="utf-8"
                )
            )
            value = record.get("last_updated_ts")
            recorded_against = record.get("coop_info_sha256")
            if not isinstance(value, str) or not isinstance(recorded_against, str):
                return None
            if recorded_against != self._coop_info_sha256():
                return None
        except Exception:
            return None
        return value

    def _coop_info_sha256(self) -> str:
        """SHA-256 of the bytes of the checkout's ``coop_info.json``."""
        return hashlib.sha256(
            (self._bound_worktree_path() / "coop_info.json").read_bytes()
        ).hexdigest()

    def _record_coop_sync_time(self, last_updated_ts: str) -> bool:
        """Store Coop's time exactly as returned; False if it cannot be stored."""
        try:
            sync_path = self._bound_worktree_path() / COOP_SYNC_FILE
            sync_path.parent.mkdir(parents=True, exist_ok=True)
            sync_path.write_text(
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

    def _coop_object_changes_nothing(self, coop_object) -> bool:
        """Whether main's sync commit would hold nothing but the new time.

        The files committed at HEAD are put in a scratch folder, Coop's
        object is written over them as the sync writes into the checkout, and
        git says what staging that would change. Git runs with its work tree,
        index and new objects all in the scratch folder, so the package's
        checkout, index, HEAD and refs are not touched. Not counted as a
        change: the generated ``README.md`` and ``edsl_version`` in the
        package's top-level ``manifest.json`` (any other ``manifest.json`` is
        content). ``coop_info.json`` is not written here; the caller checks
        its person-set keys. Any failure counts as a change.
        """
        if self._spec.object_type not in _TYPES_WHOLE_IN_PACKAGE:
            return False
        try:
            worktree_path = self._bound_worktree_path()
            git_dir = (worktree_path / ".git").resolve()
            with tempfile.TemporaryDirectory(prefix="edsl-coop-sync-") as scratch:
                # The package's own directory name: a writer may record it.
                package = Path(scratch).resolve() / "package" / worktree_path.name
                objects = Path(scratch).resolve() / "objects"
                package.mkdir(parents=True)
                objects.mkdir()
                env = {
                    "GIT_DIR": str(git_dir),
                    "GIT_WORK_TREE": str(package),
                    "GIT_INDEX_FILE": str(Path(scratch).resolve() / "index"),
                    "GIT_OBJECT_DIRECTORY": str(objects),
                    "GIT_ALTERNATE_OBJECT_DIRECTORIES": str(git_dir / "objects"),
                }

                def git(*args: str) -> str:
                    return gitpkg.git(package, *args, capture=True, env=env)

                # A committed symlink or submodule entry is never written out.
                if not gitpkg.holds_only_plain_files(worktree_path, "HEAD"):
                    return False
                git("read-tree", "HEAD")
                git("checkout-index", "-a")
                self._spec.write(package, coop_object)
                gitpkg.record_object_uuid(package)
                git("add", "-A", "-f", "--", ".")
                changed = git("diff-index", "--cached", "--name-only", "-z", "HEAD")
                for name in filter(None, changed.split("\0")):
                    if name == "README.md":
                        continue
                    if name == "manifest.json":
                        before = json.loads(git("cat-file", "blob", f"HEAD:{name}"))
                        after = json.loads((package / name).read_text(encoding="utf-8"))
                        before.pop("edsl_version", None)
                        after.pop("edsl_version", None)
                        # Compared as JSON text: Python says True == 1.
                        if json.dumps(before, sort_keys=True) == json.dumps(
                            after, sort_keys=True
                        ):
                            continue
                    return False
                return True
        except Exception:
            return False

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
        self._bind(path)
        worktree_path = self._bound_worktree_path()
        gitpkg.init_package(worktree_path, error_cls=self._spec.error_cls)
        extra_info = self._spec.write(worktree_path, self._instance)
        if coop_info is not None:
            self._write_coop_info(coop_info)
            # This commit carries Coop's time, so it replaces the record even
            # when coop_info.json comes out byte for byte the same.
            try:
                (worktree_path / COOP_SYNC_FILE).unlink(missing_ok=True)
            except OSError:
                pass  # no file there to read a record from
        gitpkg.record_object_uuid(worktree_path)
        for key, value in extra_info.items():
            if key.isidentifier():
                setattr(self, key, value)
        info = {**self._commit_package_changes(message), **extra_info}
        self._remember()
        return info

    def _commit_package_changes(self, message: str) -> dict:
        """Commit what was written to the checkout; the object is not."""
        with self._own_action():
            return self._commit_checkout(message)

    def _commit_checkout(self, message: str) -> dict:
        if self.path is None:
            raise ValueError(
                f"This {self._spec.object_type} is not bound to a git package path."
            )
        worktree_path = self._bound_worktree_path()
        self._stage(worktree_path)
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
                "comments",  # bound to the loaded object's accessor
            }:
                continue
            setattr(self, key, value)
        self._remember()


def _full_path(path: Path) -> Path:
    """A link to a package is a file of its own: saving replaces the link."""
    return path.parent.resolve() / path.name


def _plain_dict(value: Any) -> dict:
    if isinstance(value, Mapping):
        return dict(value)
    if hasattr(value, "data") and isinstance(value.data, Mapping):
        return dict(value.data)
    if hasattr(value, "to_dict"):
        return dict(value.to_dict())
    return dict(value)
