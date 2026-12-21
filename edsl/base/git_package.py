"""Shared Git-backed package mechanics for EDSL objects."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import warnings
import zipfile
from pathlib import Path
from typing import Optional, Type
from urllib.parse import urlparse
from uuid import UUID

from edsl.base.base_exception import BaseException as EDSLBaseException


REMOTE_NAME = "origin"

# A commit that only copies Coop's version of the object into the package ends
# with this trailer. Such a commit holds nothing of the package owner's, so a
# pull may leave it behind (GitPackage._reset_past_coop_sync_commits).
COOP_SYNC_TRAILER = "Edsl-Coop-Sync: true"
COOP_SYNC_BACKUP_REF_PREFIX = "refs/edsl/coop-sync-backup/"
ARCHIVE_PACKAGE_SUFFIX = ".ep"


class GitPackageError(EDSLBaseException):
    """Raised when an underlying git command fails."""

    def __init__(self, command: list[str], stderr: str = "", stdout: str = "") -> None:
        self.command = command
        self.stderr = stderr
        self.stdout = stdout
        details = (stderr or stdout or "").strip()
        message = f"Git command failed: {_display_git_command(command)}"
        if details:
            message = f"{message}\n{details}"
        super().__init__(message)


class GitNestedRepoWarning(UserWarning):
    """Warning emitted when an EDSL Git package is nested in another Git repo."""


class GitPackage:
    """Shared helper for a Git-backed EDSL package directory."""

    def __init__(
        self,
        path: Path,
        *,
        package_suffix: str,
        object_type: str,
        display_name: Optional[str] = None,
        error_cls: Type[Exception] = GitPackageError,
    ) -> None:
        self.package_suffix = package_suffix
        self.object_type = object_type
        self.display_name = display_name
        self.error_cls = error_cls
        raw_path = Path(path)
        if raw_path.is_dir() and (raw_path / ".git").is_dir():
            self.path = raw_path
        else:
            self.path = normalize_package_path(
                raw_path, package_suffix=package_suffix, for_load=True
            )
        self.public_path: Optional[Path] = None
        ensure_git_available()
        ensure_package_repo(self.path)

    def log(self) -> list[dict]:
        text = git(
            self.path,
            "log",
            "--pretty=format:%H%x00%s%x00%ci",
            capture=True,
            error_cls=self.error_cls,
        )
        entries = []
        for line in text.splitlines():
            commit, subject, timestamp = line.split("\x00", 2)
            entries.append(
                {"commit": commit, "message": subject, "timestamp": timestamp}
            )
        return entries

    def history(self) -> list[dict]:
        return self.log()

    def branches(self) -> list[str]:
        text = git(
            self.path,
            "branch",
            "--format=%(refname:short)",
            capture=True,
            error_cls=self.error_cls,
        )
        return [line.strip() for line in text.splitlines() if line.strip()]

    def branch(self, name: str) -> None:
        git(self.path, "branch", name, error_cls=self.error_cls)

    def checkout(self, ref: str) -> None:
        ensure_clean(self.path, "checkout", error_cls=self.error_cls)
        git(self.path, "checkout", ref, error_cls=self.error_cls)

    def switch(self, name: str) -> None:
        ensure_clean(self.path, "switch", error_cls=self.error_cls)
        git(self.path, "switch", name, error_cls=self.error_cls)

    def merge(
        self,
        ref: str,
        *,
        message: Optional[str] = None,
        no_ff: bool = False,
    ) -> dict:
        """Merge ``ref`` into the current branch.

        Conflicting merges are aborted automatically so that the package
        worktree remains clean and its archive can continue to represent a
        valid committed object.
        """
        ensure_clean(self.path, "merge", error_cls=self.error_cls)
        branch = require_current_branch(self.path, error_cls=self.error_cls)
        before = head_commit(self.path, error_cls=self.error_cls)
        command = [
            "-c",
            "user.name=EDSL",
            "-c",
            "user.email=edsl@example.invalid",
            "merge",
        ]
        if no_ff:
            command.append("--no-ff")
        if message is not None:
            command.extend(["-m", message])
        else:
            command.append("--no-edit")
        command.append(ref)

        try:
            git(self.path, *command, error_cls=self.error_cls)
        except self.error_cls:
            conflicts = [
                line.strip()
                for line in git(
                    self.path,
                    "diff",
                    "--name-only",
                    "--diff-filter=U",
                    capture=True,
                    error_cls=self.error_cls,
                ).splitlines()
                if line.strip()
            ]
            if not conflicts:
                raise
            conflict_contents = {}
            for conflict_path in conflicts:
                try:
                    conflict_contents[conflict_path] = (
                        self.path / conflict_path
                    ).read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError):
                    continue
            git(self.path, "merge", "--abort", error_cls=self.error_cls)
            return {
                "status": "conflict",
                "path": str(self.path),
                "commit": before,
                "branch": branch,
                "merged_ref": ref,
                "fast_forward": False,
                "changed": [],
                "conflicts": conflicts,
                "conflict_contents": conflict_contents,
                "aborted": True,
                "message": f"merge of {ref} aborted due to conflicts",
            }

        commit = head_commit(self.path, error_cls=self.error_cls)
        if commit == before:
            return {
                "status": "unchanged",
                "path": str(self.path),
                "commit": commit,
                "branch": branch,
                "merged_ref": ref,
                "fast_forward": False,
                "changed": [],
                "conflicts": [],
                "conflict_contents": {},
                "aborted": False,
                "message": f"{ref} is already merged",
            }

        parent_line = git(
            self.path,
            "rev-list",
            "--parents",
            "-n",
            "1",
            commit,
            capture=True,
            error_cls=self.error_cls,
        ).strip()
        is_merge_commit = len(parent_line.split()) > 2
        changed = [
            line.strip()
            for line in git(
                self.path,
                "diff",
                "--name-only",
                before,
                commit,
                capture=True,
                error_cls=self.error_cls,
            ).splitlines()
            if line.strip()
        ]
        return {
            "status": "ok",
            "path": str(self.path),
            "commit": commit,
            "branch": branch,
            "merged_ref": ref,
            "fast_forward": not is_merge_commit,
            "changed": changed,
            "conflicts": [],
            "conflict_contents": {},
            "aborted": False,
            "message": message or f"Merge {ref}",
        }

    def diff(self, *refs: str) -> str:
        return git(self.path, "diff", *refs, capture=True, error_cls=self.error_cls)

    def tags(self) -> list[str]:
        text = git(self.path, "tag", "--list", capture=True, error_cls=self.error_cls)
        return [line.strip() for line in text.splitlines() if line.strip()]

    def tag(self, name: str, message: Optional[str] = None) -> dict:
        if message is None:
            git(self.path, "tag", name, error_cls=self.error_cls)
        else:
            git(
                self.path,
                "-c",
                "user.name=EDSL",
                "-c",
                "user.email=edsl@example.invalid",
                "tag",
                "-a",
                name,
                "-m",
                message,
                error_cls=self.error_cls,
            )
        return {
            "status": "ok",
            "path": str(self.path),
            "tag": name,
            "commit": git(
                self.path,
                "rev-list",
                "-n",
                "1",
                name,
                capture=True,
                error_cls=self.error_cls,
            ).strip(),
            "message": message,
        }

    def status(self) -> dict:
        changed = status_lines(self.path, error_cls=self.error_cls)
        return {
            "status": "ok",
            "path": str(self.path),
            "branch": current_branch(self.path, error_cls=self.error_cls),
            "commit": head_commit(self.path, error_cls=self.error_cls),
            "clean": len(changed) == 0,
            "changed": changed,
        }

    def remotes(self) -> dict[str, str]:
        text = git(self.path, "remote", "-v", capture=True, error_cls=self.error_cls)
        remotes: dict[str, str] = {}
        for line in text.splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[0] not in remotes:
                remotes[parts[0]] = parts[1]
        return remotes

    def remote_add(self, name: str, url: str) -> dict:
        git(self.path, "remote", "add", name, url, error_cls=self.error_cls)
        return {"status": "ok", "name": name, "url": url}

    def remote_remove(self, name: str) -> dict:
        url = remote_url(self.path, name, error_cls=self.error_cls)
        git(self.path, "remote", "remove", name, error_cls=self.error_cls)
        return {"status": "ok", "name": name, "url": url}

    def remote_set_url(self, name: str, url: str) -> dict:
        git(self.path, "remote", "set-url", name, url, error_cls=self.error_cls)
        return {"status": "ok", "name": name, "url": url}

    def fetch(
        self,
        remote: Optional[str] = None,
        branch: Optional[str] = None,
        token: Optional[str] = None,
    ) -> dict:
        remote = (
            remote
            or upstream_remote(self.path)
            or single_remote(self.path, error_cls=self.error_cls)
        )
        if remote is None:
            raise ValueError("No git remote configured for this EDSL package.")
        url = remote_url(self.path, remote, error_cls=self.error_cls)
        auth_env = http_auth_git_env(url, token)
        if branch is None:
            git(self.path, "fetch", remote, env=auth_env, error_cls=self.error_cls)
        else:
            git(
                self.path,
                "fetch",
                remote,
                branch,
                env=auth_env,
                error_cls=self.error_cls,
            )
        return {
            "status": "ok",
            "path": str(self.path),
            "remote": remote,
            "branch": branch,
            "message": f"fetched {remote}" + (f" {branch}" if branch else ""),
        }

    def push(
        self,
        remote: Optional[str] = None,
        branch: Optional[str] = None,
        token: Optional[str] = None,
    ) -> dict:
        branch = branch or require_current_branch(self.path, error_cls=self.error_cls)
        remote = (
            remote
            or upstream_remote(self.path)
            or single_remote(self.path, error_cls=self.error_cls)
        )
        if remote is None:
            if record_object_remote(self.path, error_cls=self.error_cls) is None:
                raise ValueError(
                    "No git remote configured, and Coop gave this package no git repo; "
                    "push it with 'ep push' (or obj.git.coop_push()) first."
                )
            commit_paths(
                self.path, "manifest.json", message="Record EDSL object remote",
                error_cls=self.error_cls,
            )
            remote = REMOTE_NAME

        url = remote_url(self.path, remote, error_cls=self.error_cls)
        auth_env = http_auth_git_env(url, token)
        if upstream_branch(self.path):
            git(
                self.path,
                "push",
                remote,
                branch,
                env=auth_env,
                error_cls=self.error_cls,
            )
        else:
            git(
                self.path,
                "push",
                "-u",
                remote,
                branch,
                env=auth_env,
                error_cls=self.error_cls,
            )
        update_local_bare_remote_head(url, branch, error_cls=self.error_cls)

        return {
            "status": "ok",
            "path": str(self.path),
            "commit": head_commit(self.path, error_cls=self.error_cls),
            "branch": branch,
            "remote": remote,
            "message": f"pushed {branch} to {remote}",
        }

    def pull(
        self,
        remote: Optional[str] = None,
        branch: Optional[str] = None,
        token: Optional[str] = None,
    ) -> dict:
        ensure_clean(self.path, "pull", error_cls=self.error_cls)
        branch = branch or require_current_branch(self.path, error_cls=self.error_cls)
        remote = (
            remote
            or upstream_remote(self.path)
            or single_remote(self.path, error_cls=self.error_cls)
        )
        if remote is None:
            raise ValueError("No git remote configured for this EDSL package.")

        url = remote_url(self.path, remote, error_cls=self.error_cls)
        auth_env = http_auth_git_env(url, token)
        has_upstream = bool(upstream_branch(self.path))
        try:
            if has_upstream:
                git(
                    self.path,
                    "pull",
                    "--ff-only",
                    env=auth_env,
                    error_cls=self.error_cls,
                )
            else:
                git(
                    self.path,
                    "pull",
                    "--ff-only",
                    remote,
                    branch,
                    env=auth_env,
                    error_cls=self.error_cls,
                )
        except self.error_cls:
            # Not a fast-forward, perhaps: see _reset_past_coop_sync_commits.
            # Anything else that failed (the network, auth) is raised as it was.
            if not self._reset_past_coop_sync_commits(
                remote, None if has_upstream else branch, url, token
            ):
                raise

        return {
            "status": "ok",
            "path": str(self.path),
            "commit": head_commit(self.path, error_cls=self.error_cls),
            "branch": current_branch(self.path, error_cls=self.error_cls),
            "remote": remote,
            "message": f"pulled {branch} from {remote}",
        }

    def _reset_past_coop_sync_commits(
        self, remote: str, branch: Optional[str], url: str, token: Optional[str]
    ) -> bool:
        """Make the pull possible when only Coop sync commits stand in its way.

        A pull that finds a newer version on Coop commits a copy of it to the
        package (see ``coop_sync_commit_message``). The remote does not have
        that commit, so once the remote gains a commit of its own the two
        histories have diverged and ``git pull --ff-only`` refuses, though the
        package holds nothing of its owner's that the remote lacks.

        When every commit the remote lacks is such a copy, take the branch back
        to where the histories parted, fast-forward it to the remote's commit
        and return True; the caller then syncs with Coop again as usual. The commits left behind stay reachable from
        ``refs/edsl/coop-sync-backup/<commit>``. Return False when the
        histories have not diverged, or the remote cannot be read. Raise
        ValueError (as a dirty working tree does) when they have diverged and
        the package has commits of its own: that needs a person.

        ``branch`` is None when the current branch has an upstream, which must
        then be on ``remote``.
        """
        try:
            if branch is None:
                # The branch the upstream names, asked for by name: a plain
                # fetch would leave a tracking ref in place for a branch the
                # remote no longer has.
                current = require_current_branch(self.path, error_cls=self.error_cls)

                def setting(name: str) -> str:
                    return git(
                        self.path,
                        "config",
                        "--get",
                        f"branch.{current}.{name}",
                        capture=True,
                        error_cls=self.error_cls,
                    ).strip()

                if setting("remote") != remote:
                    return False
                branch = setting("merge")
            # Made here, not by the caller: the auth env names a file holding the
            # key, which only the git command it is passed to deletes.
            git(
                self.path,
                "fetch",
                remote,
                branch,
                env=http_auth_git_env(url, token),
                error_cls=self.error_cls,
            )
            target = resolve_commit(
                self.path, "FETCH_HEAD", error_cls=self.error_cls
            )

            def only_in(ours: str, theirs: str) -> list[str]:
                return git(
                    self.path,
                    "rev-list",
                    f"{theirs}..{ours}",
                    capture=True,
                    error_cls=self.error_cls,
                ).split()

            local_only = only_in("HEAD", target)
            if not local_only or not only_in(target, "HEAD"):
                return False
            base = git(
                self.path,
                "merge-base",
                "HEAD",
                target,
                capture=True,
                error_cls=self.error_cls,
            ).strip()
            own = [
                commit
                for commit in local_only
                if not is_coop_sync_commit(
                    self.path, commit, error_cls=self.error_cls
                )
            ]
        except self.error_cls:
            # The remote cannot be read: the pull's own error says so.
            return False
        if own:
            raise ValueError(
                f"Cannot pull: this package and {remote} have each changed since "
                f"they were last in step. The package has {len(own)} commit(s) "
                f"that {remote} does not have and that are not marked as copies "
                f"of Expected Parrot's version (newest: {own[0][:12]}), and "
                f"{remote} has commits the package does not have. To keep what "
                "the package has, load it in Python with "
                "<Type>.git.load(path, sync_coop=False), run "
                f"<object>.git.fetch(remote='{remote}') and then "
                f"<object>.git.merge('{target}'). If the package has no changes "
                "of its own, clone the object again."
            ) from None
        head = local_only[0]
        git(
            self.path,
            "update-ref",
            f"{COOP_SYNC_BACKUP_REF_PREFIX}{head}",
            head,
            error_cls=self.error_cls,
        )
        # Back to where the two histories parted, then an ordinary fast-forward,
        # so that whatever git checks on a fast-forward (a file it does not track
        # in the way, a signature it was told to require) it checks here too.
        # --keep, not --hard, for the same reason.
        git(self.path, "reset", "--keep", base, error_cls=self.error_cls)
        try:
            git(self.path, "merge", "--ff-only", target, error_cls=self.error_cls)
        except self.error_cls:
            # Refused: put the branch back, so that the package (and an accessor
            # still holding this worktree) is as it was before the pull.
            git(self.path, "reset", "--keep", head, error_cls=self.error_cls)
            raise
        return True

    def ignore_in_parent(self) -> dict:
        outer_repo = outer_git_repo(self.path)
        if outer_repo is None:
            raise ValueError("This EDSL package is not inside another Git repo.")

        pattern = (
            self.path.resolve().relative_to(outer_repo).as_posix().rstrip("/") + "/"
        )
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


def ensure_git_available() -> None:
    if shutil.which("git") is None:
        raise RuntimeError("EDSL git packages require the git executable.")


def normalize_package_path(
    path, *, package_suffix: str, for_load: bool = False
) -> Path:
    path = Path(path)
    if str(path).endswith(package_suffix):
        return path
    if path.suffix:
        raise ValueError(
            f"EDSL git packages must use the {package_suffix!r} suffix; got {str(path)!r}."
        )
    candidate = path.with_name(path.name + package_suffix)
    if for_load and path.exists() and not candidate.exists():
        raise ValueError(
            f"EDSL git packages must use the {package_suffix!r} suffix; got {str(path)!r}."
        )
    return candidate


def new_package_worktree(public_path: Path) -> Path:
    safe_stem = public_path.name.replace("/", "_")
    return Path(tempfile.mkdtemp(prefix=f"edsl-{safe_stem}-"))


def unpack_package_archive(
    archive_path: Path,
    *,
    package_suffix: str,
    error_cls: Type[Exception] = GitPackageError,
) -> Path:
    archive_path = normalize_package_path(
        archive_path, package_suffix=package_suffix, for_load=True
    )
    if not archive_path.is_file():
        raise FileNotFoundError(f"No EDSL package archive at {archive_path}")
    worktree = new_package_worktree(archive_path)
    try:
        try:
            with zipfile.ZipFile(archive_path) as archive:
                for member in archive.infolist():
                    _validate_archive_member(member.filename)
                archive.extractall(worktree)
        except zipfile.BadZipFile as exc:
            raise ValueError(f"{archive_path} is not a valid EDSL package archive") from exc
        # Neutralize attacker-controlled git config/hooks BEFORE any git command
        # runs against the worktree (a .ep is a zip of a git repo and can carry
        # code that git would execute on the next edit/save). See
        # _sanitize_package_git.
        _sanitize_package_git(worktree)
        # Older archives omitted the empty refs directory after Git packed
        # all loose refs. Git requires the directory even with packed-refs.
        if (worktree / ".git/packed-refs").is_file():
            (worktree / ".git/refs").mkdir(exist_ok=True)
        ensure_package_repo(worktree, display_path=archive_path)
        return worktree
    except BaseException:
        shutil.rmtree(worktree, ignore_errors=True)
        raise


def pack_package_archive(
    worktree_path: Path,
    archive_path: Path,
    *,
    package_suffix: str,
) -> Path:
    archive_path = normalize_package_path(archive_path, package_suffix=package_suffix)
    ensure_package_repo(worktree_path)
    archive_path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(
        prefix=f".{archive_path.name}.", suffix=".tmp", dir=str(archive_path.parent)
    )
    os.close(fd)
    temp_path = Path(temp_name)
    try:
        with zipfile.ZipFile(
            temp_path, mode="w", compression=zipfile.ZIP_DEFLATED
        ) as archive:
            for file_path in sorted(worktree_path.rglob("*")):
                member_name = file_path.relative_to(worktree_path).as_posix()
                if _exclude_from_package_archive(member_name):
                    continue
                if member_name == ".git/refs" and file_path.is_dir():
                    archive.write(file_path, member_name + "/")
                    continue
                if not file_path.is_file():
                    continue
                archive.write(
                    file_path,
                    member_name,
                )
        temp_path.replace(archive_path)
    finally:
        try:
            temp_path.unlink()
        except FileNotFoundError:
            pass
    return archive_path


def _exclude_from_package_archive(member_name: str) -> bool:
    if member_name.startswith(".git/hooks/"):
        return True
    return _is_transient_git_pack_file(member_name)


def _is_transient_git_pack_file(member_name: str) -> bool:
    return member_name.startswith(".git/objects/pack/tmp_")


def _validate_archive_member(name: str) -> None:
    path = Path(name)
    if path.is_absolute() or ".." in path.parts:
        raise ValueError(f"Unsafe path in EDSL package archive: {name!r}")


# The ONLY git extensions kept when rewriting a package's config, each with a
# fixed set of allowed values. These describe how to READ the existing history
# (object hash and ref storage); none of them can cause command execution.
# Everything else is dropped — in particular ``worktreeconfig``, which would
# re-enable a per-worktree ``.git/config.worktree`` (a second place for
# command-valued keys) that this rewrite does not control.
_ALLOWED_EXTENSIONS: dict[str, frozenset[str]] = {
    "objectformat": frozenset({"sha1", "sha256"}),
    "compatobjectformat": frozenset({"sha1", "sha256"}),
    "refstorage": frozenset({"files", "reftable"}),
}

# Names (remote/branch) and ref-ish values kept verbatim must be data only —
# strict charsets prevent config injection (newlines, quotes) and any shell-ish
# content.
_SAFE_CONFIG_NAME = re.compile(r"^[A-Za-z0-9_./-]+$")
_SAFE_REFSPEC = re.compile(r"^[A-Za-z0-9_./*:+-]+$")


def _config_value(raw: str) -> str:
    """Normalize a git config value the way git itself reads it.

    Git accepts quoted values (``objectformat = "sha256"``) and trailing inline
    comments (``objectformat = sha256 # note``). Without handling these, a
    legitimately quoted object-format would fail the structural allow-list and
    the repository would be rewritten without it — later git commands would
    then read its SHA-256 history as SHA-1 and fail.
    """
    v = raw.strip()
    if v.startswith('"'):
        out = []
        i = 1
        escaped = False
        while i < len(v):
            c = v[i]
            if escaped:
                out.append(c)
                escaped = False
            elif c == "\\":
                escaped = True
            elif c == '"':
                break
            else:
                out.append(c)
            i += 1
        return "".join(out)
    # unquoted: a bare '#' or ';' starts an inline comment
    for comment in ("#", ";"):
        idx = v.find(comment)
        if idx != -1:
            v = v[:idx]
    return v.strip()


def _is_safe_remote_url(url: str) -> bool:
    """A remote URL safe to keep: a plain transport, never a command.

    Blocks the ``helper::...`` transport forms (``ext::``, ``fd::``) that run an
    arbitrary command, and anything with a newline (config injection). Allows
    only ordinary https/http/ssh/git/file URLs, scp-style ``user@host:path`` and
    absolute local paths. (``uploadpack``/``receivepack``/proxy keys, which can
    also run commands, are never copied — only ``url`` and ``fetch`` are.)
    """
    if not url or "\n" in url or "\r" in url:
        return False
    if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*::", url):  # ext::, fd::, <helper>::
        return False
    # Argument injection: a leading '-' anywhere git would read as a host/user
    # could be taken as a command-line option. Reject it.
    if re.search(r"(^|//|@)-", url):
        return False
    return bool(
        re.match(r"^(https?|ssh|git|file)://", url, re.IGNORECASE)
        or re.match(r"^[A-Za-z0-9_.-]+@[A-Za-z0-9_.-]+:", url)  # scp-style
        or url.startswith("/")  # absolute local path
    )


def _read_safe_config_structure(text: str) -> dict:
    """Extract only the non-executable, structural parts of a git config.

    Returns ``{"rfv", "extensions", "remotes", "branches"}``. Never executes
    anything and never follows ``[include]`` — a plain line scan that keeps:
      - ``core.repositoryformatversion`` (a digit),
      - allow-listed ``[extensions]`` (``_ALLOWED_EXTENSIONS``),
      - ``[remote]`` ``url`` (safe transport only) and ``fetch`` refspecs, and
      - ``[branch]`` ``remote``/``merge`` tracking info,
    so a cloned package can still ``pull``. Everything else — filters,
    fsmonitor, hooksPath, aliases, includes, credential helpers, worktreeconfig,
    remote ``uploadpack``/``receivepack``/proxy, ``ext::`` URLs — is dropped.
    """
    rfv = "0"
    extensions: list[tuple[str, str]] = []
    remotes: dict[str, dict] = {}
    branches: dict[str, dict] = {}
    section = None
    sub = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line[0] in "#;":
            continue
        if line.startswith("["):
            head = line[1:].split("]", 1)[0].strip()
            parts = head.split(None, 1)
            section = parts[0].lower()
            sub = parts[1].strip().strip('"') if len(parts) > 1 else None
            continue
        key, sep, val = line.partition("=")
        if not sep:
            continue
        key = key.strip().lower()
        val = _config_value(val)
        if section == "core" and key == "repositoryformatversion" and val.isdigit():
            rfv = val
        elif section == "extensions" and val.lower() in _ALLOWED_EXTENSIONS.get(
            key, frozenset()
        ):
            extensions.append((key, val.lower()))
        elif section == "remote" and sub and _SAFE_CONFIG_NAME.match(sub):
            r = remotes.setdefault(sub, {"url": None, "fetch": []})
            if key == "url" and _is_safe_remote_url(val):
                r["url"] = val
            elif key == "fetch" and _SAFE_REFSPEC.match(val):
                r["fetch"].append(val)
        elif section == "branch" and sub and _SAFE_CONFIG_NAME.match(sub):
            b = branches.setdefault(sub, {})
            if key == "remote" and _SAFE_CONFIG_NAME.match(val):
                b["remote"] = val
            elif key == "merge" and _SAFE_REFSPEC.match(val):
                b["merge"] = val
    return {
        "rfv": rfv,
        "extensions": extensions,
        "remotes": remotes,
        "branches": branches,
    }


def _build_safe_config(structure: dict) -> str:
    """Render the minimal, command-free config from ``_read_safe_config_structure``."""
    out = [f"[core]\n\trepositoryformatversion = {structure['rfv']}\n\tbare = false\n"]
    if structure["extensions"]:
        out.append(
            "[extensions]\n"
            + "".join(f"\t{k} = {v}\n" for k, v in structure["extensions"])
        )
    for name, remote in structure["remotes"].items():
        if not remote["url"]:
            continue
        block = f'[remote "{name}"]\n\turl = {remote["url"]}\n'
        block += "".join(f"\tfetch = {spec}\n" for spec in remote["fetch"])
        out.append(block)
    for name, branch in structure["branches"].items():
        lines = "".join(
            f"\t{k} = {branch[k]}\n" for k in ("remote", "merge") if k in branch
        )
        if lines:
            out.append(f'[branch "{name}"]\n{lines}')
    return "".join(out)


def _sanitize_package_git(worktree: Path) -> None:
    """Strip attacker-controlled git execution vectors from an unpacked package.

    A ``.ep`` is a ZIP of a git repository, so it can carry a ``.git/config``
    and ``.git/hooks`` that git would EXECUTE during an ordinary
    ``status``/``add``/``commit`` the next time the object is edited and saved
    (``core.fsmonitor``, clean/smudge filters, hooks, aliases, ``[include]``
    directives, ``ext::`` remote URLs, ...). Git deliberately never transfers
    config or hooks across a clone/fetch for exactly this reason, but a ZIP
    copies them verbatim, so we neutralize them here, before any git command
    runs against the worktree. The committed history (objects/refs) is
    untouched, so the object still loads, edits, saves and pushes normally.
    """
    git_dir = worktree / ".git"
    if not git_dir.is_dir():
        return
    # Redirection metadata: these make git read its config/hooks/objects from
    # ANOTHER location, which would sidestep the config rewrite and hook removal
    # below. Delete them so git uses only this .git directory, as sanitized.
    #   commondir            -> redirects the "common" git dir (config + hooks)
    #   config.worktree      -> per-worktree config (command-valued keys)
    #   worktrees/           -> linked-worktree metadata (its own config/hooks)
    #   objects/info/alternates -> alternate object stores
    redirects = [
        git_dir / "commondir",
        git_dir / "config.worktree",
        git_dir / "objects" / "info" / "alternates",
    ]
    for target in redirects:
        if target.is_file() or target.is_symlink():
            try:
                target.unlink()
            except OSError:
                pass
    worktrees = git_dir / "worktrees"
    if worktrees.is_dir():
        shutil.rmtree(worktrees, ignore_errors=True)
    # Submodule gitdirs: each `.git/modules/<name>` is a full repo with its own
    # config + hooks that git would run when it recurses into a submodule
    # during status/checkout. edsl objects never use submodules, so drop them.
    modules = git_dir / "modules"
    if modules.is_dir():
        shutil.rmtree(modules, ignore_errors=True)
    # Hooks: scripts git runs on commit / checkout / etc.
    hooks = git_dir / "hooks"
    if hooks.is_dir():
        shutil.rmtree(hooks, ignore_errors=True)
    # Any NESTED repository inside the worktree (a committed sub-repo, or a
    # submodule checkout) carries its own .git with its own config/hooks. Remove
    # every .git below the top level so only this sanitized one remains.
    for nested in worktree.rglob(".git"):
        if nested == git_dir:
            continue
        try:
            if nested.is_dir() and not nested.is_symlink():
                shutil.rmtree(nested, ignore_errors=True)
            else:
                nested.unlink()
        except OSError:
            pass
    # info/attributes: can bind clean/smudge/diff filters to paths. (Filter
    # *definitions* live in config, replaced below, so any tracked
    # ``.gitattributes`` filter reference is left inert.)
    info_attributes = git_dir / "info" / "attributes"
    if info_attributes.is_file():
        try:
            info_attributes.unlink()
        except OSError:
            pass
    # config: the home of every command-valued setting. Replace it wholesale
    # with a minimal config, keeping only the object-format structural keys.
    config = git_dir / "config"
    structure = {"rfv": "0", "extensions": [], "remotes": {}, "branches": {}}
    try:
        if config.is_file():
            structure = _read_safe_config_structure(config.read_text(errors="replace"))
    except OSError:
        pass
    config.write_text(_build_safe_config(structure))


def ensure_package_repo(path: Path, *, display_path: Optional[Path] = None) -> None:
    if not path.is_dir():
        raise FileNotFoundError(f"No EDSL git package at {path}")
    if not (path / ".git").is_dir():
        raise ValueError(f"{display_path or path} is not a Git-backed EDSL package")


def init_package(path: Path, *, error_cls: Type[Exception] = GitPackageError) -> None:
    path.mkdir(parents=True, exist_ok=True)
    if not (path / ".git").exists():
        git(path, "init", "-b", "main", error_cls=error_cls)


def git(
    path: Path,
    *args: str,
    capture: bool = False,
    error_cls: Type[Exception] = GitPackageError,
    env: Optional[dict[str, str]] = None,
) -> str:
    completed = run_git(["git", "-C", str(path), *args], error_cls=error_cls, env=env)
    if capture:
        return completed.stdout
    return ""


def run_git(
    command: list[str],
    *,
    error_cls: Type[Exception] = GitPackageError,
    env: Optional[dict[str, str]] = None,
) -> subprocess.CompletedProcess:
    auth_config_path = env.get("EDSL_GIT_AUTH_CONFIG") if env else None
    # Defense in depth on every git invocation, so even a config/hook that
    # slipped past _sanitize_package_git cannot run a command. edsl uses none of
    # these itself, so they are no-ops for legitimate repos:
    #   core.fsmonitor=        disable the fsmonitor hook command
    #   core.hooksPath=/dev/null  run no hooks from anywhere
    #   protocol.ext.allow=never  block the ext:: transport (arbitrary-command
    #                             remote URLs); https/file/ssh remotes still work
    # These flags harden only the EXECUTED command; the original ``command`` is
    # what callers see (error messages, _display_git_command), so the noise does
    # not leak into exceptions.
    exec_command = command
    if command and command[0] == "git":
        exec_command = [
            command[0],
            "-c",
            "core.fsmonitor=",
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "protocol.ext.allow=never",
            # never recurse into submodules (their gitdirs carry config/hooks);
            # edsl objects never use them.
            "-c",
            "submodule.recurse=false",
            "-c",
            "diff.ignoreSubmodules=all",
            # A package save immediately archives the Git object database.
            # Finish automatic repacking before the archiver enumerates it.
            "-c",
            "maintenance.autoDetach=false",
            "-c",
            "gc.autoDetach=false",
            *command[1:],
        ]
    try:
        return subprocess.run(
            exec_command,
            check=True,
            text=True,
            capture_output=True,
            env={**os.environ, **env} if env else None,
        )
    except subprocess.CalledProcessError as exc:
        raise error_cls(
            command=command, stderr=exc.stderr or "", stdout=exc.stdout or ""
        ) from exc
    finally:
        if auth_config_path:
            try:
                Path(auth_config_path).unlink()
            except FileNotFoundError:
                pass


def _display_git_command(command: list[str]) -> str:
    if len(command) >= 4 and command[0] == "git" and command[1] == "-C":
        return " ".join([command[0], *command[3:]])
    return " ".join(command)


def remote_url(
    path: Path, remote: str, *, error_cls: Type[Exception] = GitPackageError
) -> str:
    return git(
        path, "remote", "get-url", remote, capture=True, error_cls=error_cls
    ).strip()


def git_url_host(url: str) -> str:
    """``scheme://host[:port]`` of a git URL or bare host name, without credentials."""
    parsed = urlparse(url if "://" in url else f"https://{url}")
    return f"{parsed.scheme}://{parsed.netloc.rsplit('@', 1)[-1]}"


def coop_git_host() -> Optional[str]:
    """``scheme://host[:port]`` of Expected Parrot's git host, as Coop reports it;
    None when Coop can't be asked or reports none."""
    import contextlib
    import sys

    from edsl.coop import Coop

    try:
        with contextlib.redirect_stdout(sys.stderr):
            coop_client = Coop()
            response = coop_client._send_server_request(uri="api/v0/git-repos", method="GET")
            coop_client._resolve_server_response(response)
        return git_url_host(response.json()["server_url"])
    except Exception:
        return None


def http_auth_git_env(url: str, token: Optional[str] = None) -> dict[str, str]:
    """Send a key as a Bearer header, unless the URL has its own ``user:key@``
    credentials, which git then uses instead. Without an explicit ``token``, the
    Expected Parrot key goes only to Coop's git host; any other host gets none."""
    if not url.startswith(("http://", "https://")) or url != without_credentials(url):
        return {}
    if not token:
        if git_url_host(url) != coop_git_host():
            return {}
        token = expected_parrot_api_key()
    if token is None:
        raise ValueError(
            "HTTP git remote requires EXPECTED_PARROT_API_KEY for bearer auth."
        )
    fd, path = tempfile.mkstemp(prefix="edsl-git-auth-", suffix=".gitconfig")
    os.chmod(path, 0o600)
    with os.fdopen(fd, "w") as config:
        config.write("[http]\n")
        config.write(f"\textraHeader = Authorization: Bearer {token}\n")
    return {
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "include.path",
        "GIT_CONFIG_VALUE_0": path,
        "EDSL_GIT_AUTH_CONFIG": path,
    }


def read_json_at_ref(
    path: Path,
    file_path: str,
    ref: str,
    *,
    error_cls: Type[Exception] = GitPackageError,
):
    text = git(path, "show", f"{ref}:{file_path}", capture=True, error_cls=error_cls)
    return json.loads(text)


def read_manifest_file(path: Path) -> dict:
    manifest_path = path / "manifest.json"
    if not manifest_path.exists():
        return {}
    try:
        return json.loads(manifest_path.read_text())
    except json.JSONDecodeError:
        return {}


def write_manifest_dict(path: Path, manifest: dict) -> None:
    (path / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n"
    )


def has_commits(path: Path) -> bool:
    result = subprocess.run(
        ["git", "-C", str(path), "rev-parse", "--verify", "--quiet", "HEAD"],
        text=True,
        capture_output=True,
    )
    return result.returncode == 0


def coop_sync_commit_message(message: str) -> str:
    """``message`` for a commit that copies Coop's version into the package."""
    return f"{message}\n\n{COOP_SYNC_TRAILER}"


def is_coop_sync_commit(
    path: Path, commit: str, *, error_cls: Type[Exception] = GitPackageError
) -> bool:
    """Whether ``commit`` only copies Coop's version into the package: it has
    one parent and its message ends with the trailer.

    A commit edsl made for the same purpose before it wrote the trailer is not
    recognised: it took in whatever sat uncommitted in the package, so it
    cannot be told from one that holds its owner's files."""
    parents, _, message = git(
        path,
        "log",
        "-1",
        "--format=%P%x00%B",
        commit,
        capture=True,
        error_cls=error_cls,
    ).partition("\x00")
    # The trailer must start its line: git indents the messages it quotes in
    # the message of a squash, and that commit is its author's own.
    lines = [line.rstrip() for line in message.rstrip().splitlines()]
    return len(parents.split()) == 1 and bool(lines) and lines[-1] == COOP_SYNC_TRAILER


def has_staged_changes(path: Path) -> bool:
    result = subprocess.run(
        ["git", "-C", str(path), "diff", "--cached", "--quiet"],
        text=True,
        capture_output=True,
    )
    return result.returncode == 1


def archived_content_changes(worktree: Path, commit: str) -> list[str]:
    """Compare the extracted files with the saved tree, using a fresh index.

    The archive's Git configuration and index describe its author's checkout.
    A review needs the committed files regardless of local filters or index flags.
    """
    with tempfile.TemporaryDirectory(prefix="edsl-package-check-") as scratch:
        repo = Path(scratch)
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(
            GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_ATTR_NOSYSTEM="1"
        )

        def query(*args):
            return subprocess.run(
                ["git", *args], cwd=repo, env=env, check=True, capture_output=True
            ).stdout

        format_args = ["--object-format=sha256"] if len(commit) == 64 else []
        query("init", "--bare", "--template=", *format_args)
        env.update(
            GIT_DIR=str(repo),
            GIT_WORK_TREE=str(worktree.resolve()),
            GIT_OBJECT_DIRECTORY=str((worktree / ".git" / "objects").resolve()),
        )
        query("read-tree", commit)
        changes = os.fsdecode(
            query(
                "-c",
                "core.filemode=false",
                "-c",
                "core.autocrlf=true",
                "diff",
                "--name-only",
                "-z",
                "--ignore-submodules=all",
                "--no-ext-diff",
                "--no-textconv",
                commit,
                "--",
            )
        )
        return changes.rstrip("\0").split("\0") if changes else []


def status_lines(
    path: Path, *, error_cls: Type[Exception] = GitPackageError
) -> list[str]:
    text = git(path, "status", "--porcelain", capture=True, error_cls=error_cls)
    return [line.strip() for line in text.splitlines() if line.strip()]


def ensure_clean(
    path: Path, operation: str, *, error_cls: Type[Exception] = GitPackageError
) -> None:
    changed = status_lines(path, error_cls=error_cls)
    if changed:
        raise ValueError(
            f"Cannot {operation}: dirty working tree in {path}. Commit or discard changes first: {changed}. "
            "Run <object>.git.status() for details."
        )


def current_branch(
    path: Path, *, error_cls: Type[Exception] = GitPackageError
) -> Optional[str]:
    branch = git(
        path, "branch", "--show-current", capture=True, error_cls=error_cls
    ).strip()
    return branch or None


def require_current_branch(
    path: Path, *, error_cls: Type[Exception] = GitPackageError
) -> str:
    branch = current_branch(path, error_cls=error_cls)
    if branch is None:
        raise ValueError("Cannot push or pull from a detached HEAD.")
    return branch


def head_commit(path: Path, *, error_cls: Type[Exception] = GitPackageError) -> str:
    return git(path, "rev-parse", "HEAD", capture=True, error_cls=error_cls).strip()


def resolve_commit(
    path: Path, ref: str, *, error_cls: Type[Exception] = GitPackageError
) -> str:
    return git(
        path, "rev-parse", f"{ref}^{{commit}}", capture=True, error_cls=error_cls
    ).strip()


def upstream_branch(path: Path) -> Optional[str]:
    result = subprocess.run(
        ["git", "-C", str(path), "rev-parse", "--abbrev-ref", "@{u}"],
        text=True,
        capture_output=True,
    )
    if result.returncode != 0:
        return None
    return result.stdout.strip() or None


def upstream_remote(path: Path) -> Optional[str]:
    upstream = upstream_branch(path)
    if upstream is None or "/" not in upstream:
        return None
    return upstream.split("/", 1)[0]


def single_remote(
    path: Path, *, error_cls: Type[Exception] = GitPackageError
) -> Optional[str]:
    remotes = [
        line.strip()
        for line in git(path, "remote", capture=True, error_cls=error_cls).splitlines()
        if line.strip()
    ]
    if len(remotes) == 1:
        return remotes[0]
    if len(remotes) > 1:
        raise ValueError("Multiple git remotes configured; pass remote=... explicitly.")
    return None


def clone_destination(path, *, package_suffix: str) -> Path:
    return normalize_package_path(path, package_suffix=package_suffix)


def outer_git_repo(path: Path) -> Optional[Path]:
    parent = path.parent if path.parent != Path("") else Path(".")
    while not parent.exists() and parent != parent.parent:
        parent = parent.parent
    result = subprocess.run(
        ["git", "-C", str(parent), "rev-parse", "--show-toplevel"],
        text=True,
        capture_output=True,
    )
    if result.returncode != 0:
        return None
    repo = Path(result.stdout.strip()).resolve()
    resolved_path = path.resolve()
    if repo == resolved_path:
        return None
    return repo


def warn_if_nested_in_outer_repo(
    path: Path, *, warned_paths: set[Path], warning_cls: Type[Warning]
) -> None:
    resolved_path = path.resolve()
    if resolved_path in warned_paths:
        return
    outer_repo = outer_git_repo(path)
    if outer_repo is None:
        return
    warned_paths.add(resolved_path)
    warnings.warn(
        "This EDSL package is itself a Git repository and is being saved inside another Git repository.\n\n"
        f"Outer repo: {outer_repo}\nPackage: {resolved_path}\n\n"
        "Git will treat this as an embedded repository. Usually you should add the package path to the outer "
        "repo's .gitignore or intentionally manage it as a submodule.",
        warning_cls,
        stacklevel=3,
    )


def expected_parrot_api_key() -> Optional[str]:
    from edsl.config import CONFIG

    token = CONFIG.get("EXPECTED_PARROT_API_KEY")
    if not token or token == "None":
        return None
    return token


OBJECT_REPO_PATTERN = re.compile(r"/obj-([0-9a-f-]{36})(?:\.git)?/?$", re.IGNORECASE)


def carry_package_metadata(existing_manifest: dict, manifest: dict) -> None:
    """Keep what a rebuilt manifest must not lose: the package's remotes, and
    its ``object_uuid`` and ``remote_url`` (see ``record_object_uuid``)."""
    existing_remotes = manifest_remotes(existing_manifest)
    if existing_remotes:
        manifest["remotes"] = existing_remotes
    if "primary_remote" in existing_manifest:
        manifest["primary_remote"] = existing_manifest["primary_remote"]
    elif isinstance(existing_manifest.get("remote"), dict) and existing_manifest["remote"].get("name"):
        manifest["primary_remote"] = existing_manifest["remote"]["name"]
    for key in ("object_uuid", "remote_url"):
        if existing_manifest.get(key):
            manifest[key] = existing_manifest[key]


def record_object_uuid(path: Path) -> Optional[str]:
    """Copy the package's Coop object uuid into its manifest as ``object_uuid``,
    and return it; None for a package never pushed to Coop.

    Coop picks the uuid on the first push, and ``coop_info.json`` keeps it. The
    same uuid names the package's ``obj-<uuid>`` git repo. Writes the manifest
    without committing it.
    """
    manifest = read_manifest_file(path)
    try:
        object_uuid = str(UUID(str(_coop_info(path)["uuid"])))
    except (KeyError, ValueError):
        return manifest.get("object_uuid")
    if manifest.get("object_uuid") != object_uuid:
        manifest["object_uuid"] = object_uuid
        write_manifest_dict(path, manifest)
    return object_uuid


def _coop_info(path: Path) -> dict:
    info_path = path / "coop_info.json"
    try:
        return json.loads(info_path.read_text()) if info_path.exists() else {}
    except json.JSONDecodeError:
        return {}


def _origin_url(path: Path) -> Optional[str]:
    result = subprocess.run(
        ["git", "-C", str(path), "config", "--get", f"remote.{REMOTE_NAME}.url"],
        text=True,
        capture_output=True,
    )
    return result.stdout.strip() or None


def uuid_from_remote_url(url: Optional[str]) -> Optional[str]:
    """The uuid in an ``.../obj-<uuid>.git`` repo URL, or None for any other URL."""
    match = OBJECT_REPO_PATTERN.search(urlparse(url).path) if url else None
    return match.group(1).lower() if match else None


def without_credentials(url: str) -> str:
    """The URL without a ``user:key@`` part, so a key never lands in a package."""
    parsed = urlparse(url)
    if "@" not in parsed.netloc:
        return url
    return parsed._replace(netloc=parsed.netloc.rsplit("@", 1)[1]).geturl()


def record_object_remote(
    path: Path, *, error_cls: Type[Exception] = GitPackageError
) -> Optional[str]:
    """Point ``origin`` and the manifest's ``remote_url`` at the package's
    ``obj-<uuid>`` repo, and return that URL; None when Coop gave none.

    Coop returns the repo's URL as ``git_remote_url`` when an ``.ep`` package is
    pushed (``git_repo=True``), creating the repo the first time, and
    ``coop_info.json`` keeps it. So a package goes to Coop first. Writes the
    manifest without committing it. An ``origin`` that is some other repo is
    left alone and refused.
    """
    object_uuid = record_object_uuid(path)
    if object_uuid is None:
        raise error_cls(
            ["git", "push", REMOTE_NAME],
            stderr=(
                "This package has no Expected Parrot object yet; push it with "
                "'ep push' (or obj.git.coop_push()) to create it and its git repo."
            ),
        )
    manifest = read_manifest_file(path)
    origin = _origin_url(path)
    if origin is not None and uuid_from_remote_url(origin) is None:
        raise error_cls(
            ["git", "remote", "get-url", REMOTE_NAME],
            stderr=(
                f"{REMOTE_NAME} is {without_credentials(origin)}, not an Expected Parrot "
                f"repo; rename or remove that remote to push to Expected Parrot."
            ),
        )
    url = _coop_info(path).get("git_remote_url")
    if not url:
        return None
    if origin is None:
        git(path, "remote", "add", REMOTE_NAME, url, error_cls=error_cls)
    elif origin != url:
        git(path, "remote", "set-url", REMOTE_NAME, url, error_cls=error_cls)
    if manifest.get("remote_url") != url:
        manifest["remote_url"] = url
        write_manifest_dict(path, manifest)
    return url


def clone_package(
    url: str,
    destination: Path,
    *,
    package_suffix: str,
    token: Optional[str] = None,
    error_cls: Type[Exception] = GitPackageError,
) -> Optional[Path]:
    """``git clone`` a repo into a package at ``destination``, adding no commit,
    and return its worktree; None, writing nothing, when the repo has no
    commits. A ``user:key@`` in the URL is used for the clone only; ``origin``
    keeps the URL without it."""
    worktree_path = new_package_worktree(destination)
    try:
        run_git(
            ["git", "clone", "-o", REMOTE_NAME, url, str(worktree_path)],
            error_cls=error_cls,
            env=http_auth_git_env(url, token),
        )
        if not has_commits(worktree_path):
            shutil.rmtree(worktree_path, ignore_errors=True)
            return None
        if without_credentials(url) != url:
            git(
                worktree_path,
                "remote",
                "set-url",
                REMOTE_NAME,
                without_credentials(url),
                error_cls=error_cls,
            )
        if read_manifest_file(worktree_path).get("object_type") == "FileTree":
            from edsl.file_trees.asset_transport import hydrate_clone
            hydrate_clone(worktree_path, url)
        pack_package_archive(worktree_path, destination, package_suffix=package_suffix)
    except BaseException:
        shutil.rmtree(worktree_path, ignore_errors=True)
        raise
    return worktree_path


def commit_paths(
    path: Path, *paths: str, message: str, error_cls: Type[Exception] = GitPackageError
) -> None:
    """Commit ``paths`` as EDSL if any of them changed."""
    git(path, "add", "-A", "--", *paths, error_cls=error_cls)
    if has_staged_changes(path):
        git(
            path,
            "-c",
            "user.name=EDSL",
            "-c",
            "user.email=edsl@example.invalid",
            "commit",
            "-m",
            message,
            error_cls=error_cls,
        )


def manifest_remotes(manifest: dict) -> dict:
    remotes = manifest.get("remotes")
    if isinstance(remotes, dict):
        return dict(remotes)
    legacy_remote = manifest.get("remote")
    if isinstance(legacy_remote, dict) and legacy_remote.get("name"):
        name = legacy_remote["name"]
        metadata = {key: value for key, value in legacy_remote.items() if key != "name"}
        if "kind" not in metadata:
            metadata["kind"] = (
                "edsl_git_server" if metadata.get("server_uuid") else "git"
            )
        return {name: metadata}
    return {}


def update_local_bare_remote_head(
    url: str,
    branch: str,
    *,
    error_cls: Type[Exception] = GitPackageError,
) -> None:
    """Point local bare test remotes at the branch we just pushed."""
    parsed = urlparse(url)
    if parsed.scheme and parsed.scheme != "file":
        return
    remote_path = Path(parsed.path if parsed.scheme == "file" else url).expanduser()
    if not remote_path.is_dir():
        return
    result = subprocess.run(
        ["git", "-C", str(remote_path), "config", "--get", "core.bare"],
        text=True,
        capture_output=True,
    )
    if result.returncode != 0 or result.stdout.strip() != "true":
        return
    run_git(
        ["git", "-C", str(remote_path), "symbolic-ref", "HEAD", f"refs/heads/{branch}"],
        error_cls=error_cls,
    )
