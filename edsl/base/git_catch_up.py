"""A survey with a shared git repo gets Coop's changes only through that repo.

Coop is asked to bring the repo up to date (the catch-up route), then the copy
fast-forwards from it. Coop's version is never committed here, so a copy with no
work of its own can always pull. A push goes to git first, then to Coop.

This is for a *covered* copy: a Survey package on ``main`` whose ``origin`` is
named after the uuid in its ``coop_info.json``. ``NotCovered`` tells the caller
to do what it does for every other package.
"""

from __future__ import annotations

import contextlib
import itertools
import json
import re
import shlex
import sys
import time
import warnings
from pathlib import Path
from typing import Any, Mapping, Optional
from uuid import UUID

from edsl.base import git_package as gitpkg

BRANCH = "main"
TRACKING_REF = f"refs/remotes/{gitpkg.REMOTE_NAME}/{BRANCH}"

# Time limits in seconds. The route may take over a minute and a half, so a push
# waits for it; opening does not. The route leaves the reserve to git.
SYNC_LIMIT = 30
PUSH_LIMIT = 100
GIT_RESERVE = 10


class NotCovered(Exception):
    """This package is not a survey with a shared git repo."""


class OtherAddress(NotCovered):
    """The package's origin is not the address Coop gives for its repo."""


class CatchUpError(RuntimeError):
    """A pull or push stopped; the message says what to do."""


class CoopStepError(RuntimeError):
    """The git repo has the survey, but the Coop part of the push failed.
    ``result`` is what ``coop_push`` returns; running it again is safe."""

    def __init__(self, result: dict, left: list[str], error: Exception) -> None:
        super().__init__(
            "The survey's git repo has your version, but the push to Coop after it "
            f"failed: {error}\nStill to do on Coop: {', '.join(left)}. Push again "
            "with the same options to finish."
        )
        self.result = result


class _EmptyRepo(Exception):
    """The repo answered, and has no commits yet."""


def _covered_uuid(git) -> Optional[str]:
    if git._spec.object_type != "Survey" or git.worktree_path is None:
        return None
    path = git.worktree_path
    origin = gitpkg._origin_url(path) or ""
    try:
        object_uuid = str(UUID(str(gitpkg._coop_info(path)["uuid"])))
    except (KeyError, TypeError, ValueError):
        return None
    named_after_it = (
        origin.endswith(".git") and gitpkg.uuid_from_remote_url(origin) == object_uuid
    )
    if named_after_it and gitpkg.current_branch(path) == BRANCH:
        return object_uuid
    return None


def is_covered(git) -> bool:
    """Read from the package alone, without network."""
    return _covered_uuid(git) is not None


@contextlib.contextmanager
def all_or_nothing(git):
    """If the block fails, put the checkout and the accessor back as they were."""
    from edsl.base.git_accessor import COOP_SYNC_FILE

    path = git._bound_worktree_path()
    record = path / COOP_SYNC_FILE
    old_record = record.read_bytes() if record.is_file() else None
    head = gitpkg.head_commit(path)
    clean = not gitpkg.status_lines(path)
    commit, branch = git.commit, git.current_branch
    try:
        yield
    except BaseException:
        git.commit, git.current_branch = commit, branch
        if clean:
            gitpkg.git(path, "reset", "-q", "--hard", head)
            gitpkg.git(path, "clean", "-fdq")
        if old_record is not None:
            record.write_bytes(old_record)
        elif record.is_file():
            record.unlink()
        raise


@contextlib.contextmanager
def _coop_requests(seconds: Optional[float] = None):
    """Coop requests that ask nothing and keep stdout free for JSON."""
    from edsl.coop.coop import noninteractive_requests, request_deadline

    limit = contextlib.nullcontext() if seconds is None else request_deadline(seconds)
    with noninteractive_requests(), contextlib.redirect_stdout(sys.stderr), limit:
        yield


def _unused_name(path: Path, word: str) -> Path:
    names = (path.with_suffix(f".{word}{n}.ep") for n in itertools.chain([""], itertools.count(2)))
    return next(name for name in names if not name.exists())


def _stored_form(survey: Mapping[str, Any]) -> str:
    """A survey's JSON without what Coop's copy and a package write differently:
    the version and class names, nulls, and the order of the keys. It is
    compared as it is: a question built from it can lose constraints."""

    def bare(item: Mapping[str, Any]) -> dict:
        names = ("edsl_version", "edsl_class_name")
        return {k: v for k, v in item.items() if k not in names and v is not None}

    questions = [bare(question) for question in survey["questions"]]
    return json.dumps({**bare(survey), "questions": questions}, sort_keys=True)


def _warn(message: str) -> None:
    warnings.warn(message, stacklevel=2)


class _SharedRepo:
    """One operation of a covered copy: one Coop server, one time limit.

    Making it asks Coop for the survey's metadata, so ``time`` is always read
    before the route is called. ``check_address`` comes before anything is sent
    to ``origin``: the package's own files prove nothing.
    """

    def __init__(self, git, expected_parrot_url: Optional[str], seconds: float) -> None:
        from edsl.coop import Coop

        object_uuid = _covered_uuid(git)
        if object_uuid is None:
            raise NotCovered
        self.git = git
        self.path = git._bound_worktree_path()
        self.uuid = object_uuid
        self.ends_at = time.monotonic() + seconds
        self.problem = ""
        self.coop = Coop(url=expected_parrot_url)
        self.metadata = dict(self.coop.get_metadata(object_uuid))
        if self.metadata.get("uuid") != object_uuid:
            raise ValueError("Coop answered about another object.")
        self.time = self.metadata.get("last_updated_ts")
        self.moved = self.time is not None and self.time != git._last_synced_time(
            git._read_coop_info()
        )
        self.address = ""

    def check_address(self) -> None:
        response = self.coop._send_server_request(uri="api/v0/git-repos", method="GET")
        self.coop._resolve_server_response(response)
        server_url = response.json().get("server_url")
        if not server_url:
            raise ValueError("Coop did not name its git server.")
        origin = gitpkg._origin_url(self.path)
        expected = (
            re.escape(server_url.rstrip("/"))
            + r"/(?!\.+/)[^/?#@%\\\s\"']+/"
            + re.escape(f"obj-{self.uuid}.git")
        )
        if not re.fullmatch(expected, origin):
            raise OtherAddress
        self.address = origin

    # --- git ---

    def _time_left(self) -> float:
        return max(self.ends_at - time.monotonic(), 0.001)

    def _remote_git(self, *args: str, capture: bool = False) -> str:
        """Run git against the checked address: with this server's key and no
        other, no redirects and no password prompt."""
        env = {"GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": ""}
        key = getattr(self.coop, "api_key", None)
        if key and self.address.startswith(("http://", "https://")):
            env.update(gitpkg.bearer_git_env(key, self.address))
        return gitpkg.git(
            self.path,
            "-c", "credential.helper=",
            "-c", "http.followRedirects=false",
            *args,
            capture=capture,
            env=env,
            timeout=self._time_left(),
        )

    def fetch(self) -> None:
        refspec = f"+refs/heads/{BRANCH}:{TRACKING_REF}"
        if self._ask_git("symbolic-ref", "--quiet", TRACKING_REF):
            # The fetch would write to the branch it stands for.
            gitpkg.git(self.path, "symbolic-ref", "--delete", TRACKING_REF)
        try:
            self._remote_git("fetch", "--no-tags", self.address, refspec)
        except gitpkg.GitPackageError:
            if not self._remote_git("ls-remote", self.address, capture=True).strip():
                raise _EmptyRepo("The survey's git repo has no commits yet.") from None
            raise

    def push(self) -> None:
        ref = f"refs/heads/{BRANCH}"
        try:
            self._remote_git("push", self.address, f"{ref}:{ref}")
        except gitpkg.GitPackageError as exc:
            with contextlib.suppress(Exception):
                self.fetch()
            self.stop_if_repo_is_ahead()
            raise CatchUpError(
                f"The git push failed, so Coop was not changed either. Your version is "
                f"saved in {self.git.path}; push again.\n{exc}"
            ) from exc
        gitpkg.git(self.path, "update-ref", "--no-deref", TRACKING_REF, ref)
        gitpkg.update_local_bare_remote_head(self.address, BRANCH)
        self.git._pack_archive()

    def _ask_git(self, *args: str) -> Optional[str]:
        """The answer of a local git question; None when it is no."""
        answer = gitpkg.ask_git(self.path, *args)
        return answer.stdout.strip() if answer.returncode == 0 else None

    def contains(self, commit: str, ref: str) -> bool:
        """Whether ``ref`` contains ``commit``; False when either is missing."""
        return self._ask_git("merge-base", "--is-ancestor", commit, ref) is not None

    def tracked(self) -> Optional[str]:
        """The repo's newest commit as of the last fetch or push."""
        return self._ask_git("rev-parse", "--verify", "--quiet", TRACKING_REF)

    def has_own_work(self) -> bool:
        return (
            not self.contains("HEAD", TRACKING_REF)
            or bool(gitpkg.status_lines(self.path))
            or self.git._edited()
        )

    def stop_if_repo_is_ahead(self) -> None:
        """Never fast-forward in a push: after a half-finished push that could
        quietly swap the person's edit for an older survey."""
        tracked = self.tracked()
        if tracked is None or self.contains(tracked, "HEAD"):
            return
        if self.has_own_work():
            raise CatchUpError(self.work_on_both_sides())
        raise CatchUpError(
            "The survey's git repo has newer commits, so nothing was sent to Coop. "
            f"Run `ep pull {shlex.quote(str(self.git.path))}`, then push again."
        )

    def forward(self, coop_time: Optional[str] = None, tracked_before=None) -> dict:
        """Fast-forward to the fetched commit, and record Coop's time if given."""
        git = self.git
        head = target = gitpkg.head_commit(self.path)
        if not self.contains(TRACKING_REF, "HEAD"):
            target = self.tracked()
            clean = not gitpkg.status_lines(self.path) and not git._edited()
            if not clean or not self.contains("HEAD", TRACKING_REF):
                raise CatchUpError(self.work_on_both_sides())
            if not self._names_this_survey(target):
                raise CatchUpError(
                    "The newest commit in the survey's git repo has no Coop info for "
                    f"this survey, so {git.path} was left as it is."
                )
            if not gitpkg.holds_only_plain_files(self.path, target):
                raise CatchUpError(
                    "The newest commit in the survey's git repo holds a link or another "
                    f"entry that is not a plain file, so {git.path} was left as it is."
                )
        loaded = None
        if not git._edited() and (git.commit != target or git._is_stale()):
            loaded = git._load_from_worktree(target)
        with all_or_nothing(git):
            if target != head:
                gitpkg.git(self.path, "merge", "-q", "--ff-only", target)
            recorded = coop_time is not None and git._record_coop_sync_time(coop_time)
            if not recorded and (target != head or self.tracked() != tracked_before):
                git._pack_archive()
        if loaded is not None:
            git._spec.refresh(git._instance, loaded)
            git._copy_loaded_accessor_state(loaded)
            git.commit, git.current_branch = target, BRANCH
        return self.report("ok" if target != head else "unchanged")

    def _names_this_survey(self, commit: str) -> bool:
        try:
            info = gitpkg.read_json_at_ref(self.path, "coop_info.json", commit)
            return str(UUID(str(info["uuid"]))) == self.uuid
        except (gitpkg.GitPackageError, KeyError, TypeError, ValueError):
            return False

    def report(self, status: str) -> dict:
        return {
            "status": status,
            "path": str(self.git.path),
            "commit": gitpkg.head_commit(self.path),
            "branch": BRANCH,
            "remote": gitpkg.REMOTE_NAME,
            "message": "no changes" if status == "unchanged" else
            f"pulled {BRANCH} from {gitpkg.REMOTE_NAME}",
        }

    # --- Coop ---

    def catch_up(self) -> dict:
        """Ask Coop to put its version in the repo. Its answer, or {} with the
        reason in ``problem``."""
        from edsl.coop.coop import request_deadline

        try:
            with request_deadline(self._time_left() - GIT_RESERVE):
                response = self.coop._send_server_request(
                    uri=f"api/v0/git-repos/{self.uuid}/catch-up", method="POST"
                )
        except Exception as exc:
            self.problem = f"Coop did not answer in time or could not be reached: {exc}"
            return {}
        try:
            body = dict(response.json())
        except Exception:
            body = {}
        if response.status_code == 200:
            self.problem = "Coop's version was not found in the git repo."
            return body
        self.problem = {
            404: "Coop did not do it: you may not edit this survey, or it is not ready.",
            422: "Coop cannot put its version in git. A push stops for as long as that is so.",
            503: "Coop was busy. Try again in a minute.",
        }.get(response.status_code, "Coop could not do it.")
        self.problem += f" ({response.status_code}: {body.get('detail', 'no details')})"
        return {}

    def confirmed(self, answer: Mapping[str, Any]) -> bool:
        """Whether the fetched repo surely has Coop's version."""
        head = str(answer.get("head_sha"))
        if (
            answer.get("status") in ("in_sync", "committed")
            and re.fullmatch("[0-9a-f]{40,64}", head)
            and self.contains(head, TRACKING_REF)
        ):
            return True
        from edsl.surveys.survey_git import _read_survey_dict_at_ref

        try:
            on_coop = self.coop.pull(self.uuid, "survey", raw=True)
            in_git = _read_survey_dict_at_ref(self.path, TRACKING_REF)
            if time.monotonic() >= self.ends_at:
                return False
            return _stored_form(on_coop) == _stored_form(in_git)
        except Exception:
            return False

    def stop_if_commit_is_incomplete(self) -> None:
        """What goes to git must be the survey that then goes to Coop."""
        from edsl.surveys.survey_git import _read_survey_dict_at_ref

        problem: Any = "It differs from the survey in memory."
        try:
            in_memory = self.git._instance.to_dict(add_edsl_version=False)
            in_memory = json.loads(json.dumps(in_memory))  # JSON has text keys
            in_git = _read_survey_dict_at_ref(self.path, "HEAD")
            if _stored_form(in_git) == _stored_form(in_memory):
                return
        except Exception as exc:
            problem = exc
        raise CatchUpError(
            f"The last commit in {self.git.path} does not hold the whole survey, so "
            f"nothing was sent. {problem}"
        )

    def work_on_both_sides(self, only_on_coop: bool = False) -> str:
        file = shlex.quote(str(self.git.path))
        backup = shlex.quote(str(_unused_name(Path(self.git.path), "backup")))
        done, first = "you are done", []
        if self.git._edited():
            unsaved = str(_unused_name(Path(self.git.path), "unsaved"))
            done = f"only the change in {unsaved} is left to make and push"
            first = [
                "This survey has a change that is not saved, so it will not be in the "
                f"backup. Save it to another file: `.git.save({unsaved!r})`."
            ]
        steps = [
            f"Move your copy aside: `mv {file} {backup}`.",
            f"Get a fresh one: `ep clone {shlex.quote(self.address)} --path {file}`.",
            "Make your change again in the fresh copy. The backup still has it: "
            f"`ep log {backup}` lists its commits, `ep surveys diff {backup}` shows the "
            f"last change, and `ep inspect {backup} --ref <commit> --save <new name>.ep` "
            "takes out one version.",
            f"Run `ep push {file}`.",
        ]
        if only_on_coop:
            steps.insert(
                0,
                f"Run `ep push {file}`. If it goes through, {done}. If it says "
                "to pull, or again that there is work on both sides, go on with the next "
                "step.",
            )
        return (
            f"There is work on both sides: {self.git.path} has changes the survey's git "
            "repo lacks, and there is a newer version on Coop or in that repo. Your "
            "copy was left as it is. To combine them:\n"
            + "\n".join(f"{n}. {step}" for n, step in enumerate(first + steps, 1))
        )


def sync(git, *, pull: bool = False, expected_parrot_url: Optional[str] = None) -> Optional[dict]:
    """Bring a covered copy up to date, on opening or, with ``pull``, for a pull.

    Opening never fails and sends nothing to git unless Coop's time moved. A pull
    always fetches, and fails when both sides have commits. None when opening
    finds nothing new. Raises ``NotCovered`` before it changes anything.
    """
    if not is_covered(git):
        raise NotCovered
    with _coop_requests(SYNC_LIMIT):
        try:
            repo = _SharedRepo(git, expected_parrot_url, SYNC_LIMIT)
            if not pull and not repo.moved:
                return None
            repo.check_address()
        except NotCovered:
            raise
        except Exception as exc:
            _warn(f"Coop could not be asked for a newer version of {git.path}: {exc}")
            return {"status": "unchanged", "path": str(git.path), "message": "no changes"}
        try:
            return _bring_in(repo, pull)
        except Exception as exc:
            if pull:
                raise
            _warn(f"{git.path} was opened as it is. {exc}")
            return repo.report("unchanged")


def _bring_in(repo: _SharedRepo, pull: bool) -> dict:
    before = repo.tracked()
    if pull and (not repo.moved or repo.has_own_work()):
        repo.fetch()
        info = repo.forward(tracked_before=before)
        if not repo.moved:
            return info
    if repo.has_own_work():
        _warn(repo.work_on_both_sides(only_on_coop=True))
        return repo.report("unchanged")
    answer = repo.catch_up()
    try:
        repo.fetch()
    except Exception as exc:
        # What the copy has of the repo came inside the package: it proves nothing.
        repo.problem = f"The git repo could not be read: {exc}"
        confirmed, info = False, repo.report("unchanged")
    else:
        confirmed = repo.confirmed(answer)
        info = repo.forward(repo.time if confirmed else None, before)
    if not confirmed:
        _warn(
            f"Coop may have a newer version than {repo.git.path}. {repo.problem}"
        )
    return info


def push(
    git, saved: dict, details: Mapping[str, Any], *, expected_parrot_url: Optional[str] = None
) -> dict:
    """Push a covered copy that was just saved: to git, then to Coop.

    Nothing is sent until it is sure that git has Coop's version. Coop's new time
    is not recorded afterwards: it may belong to somebody else's save. The next
    open, pull or push asks the route once and records it then.
    """
    if not is_covered(git):
        raise NotCovered
    with _coop_requests(PUSH_LIMIT):
        try:
            repo = _SharedRepo(git, expected_parrot_url, PUSH_LIMIT)
            repo.check_address()
        except NotCovered:
            raise
        except Exception as exc:
            raise CatchUpError(
                f"Coop could not be asked about this survey, so nothing was sent. Your "
                f"version is saved in {git.path}; push again.\n{exc}"
            ) from exc
        repo.coop._validate_alias(details.get("alias"))
        visibility = details.get("visibility")
        if visibility not in (None, repo.metadata.get("visibility")):
            # Git and the content go first, so they would go out as Coop has it now.
            raise CatchUpError(
                "The survey has another visibility on Coop, so nothing was sent. Your "
                f"version is saved in {git.path}. First run `ep update-metadata "
                f"{repo.uuid} --visibility {shlex.quote(visibility)}`, then push again."
            )
        repo.stop_if_commit_is_incomplete()
        if repo.moved:
            _make_sure_git_has_coops_version(repo)
        repo.stop_if_repo_is_ahead()
        if repo.moved and not git._record_coop_sync_time(repo.time):
            raise CatchUpError(
                f"{git.path} could not be written, so nothing was sent. Push again."
            )
    repo.ends_at = time.monotonic() + PUSH_LIMIT
    repo.push()
    details = {key: value for key, value in details.items() if value is not None}
    left = ["the survey itself", *details]
    result = {
        **saved,
        "coop_info": {**git._read_coop_info(), **repo.metadata},
        "git": {**repo.report("ok"), "message": f"pushed {BRANCH} to {gitpkg.REMOTE_NAME}"},
    }
    with _coop_requests():
        try:
            # The content first: after a failure Coop's time must not have moved,
            # or the next push would let Coop's old survey cover the new one.
            repo.coop.patch(url_or_uuid=repo.uuid, value=git._instance, git_repo=True)
            left.pop(0)
            if details:
                repo.coop.patch(url_or_uuid=repo.uuid, **details)
        except Exception as exc:
            raise CoopStepError(result, left, exc) from exc
        result["coop_info"].update(details)
        if "alias" in details:
            result["coop_info"].pop("alias_url", None)  # it has the old alias
        with contextlib.suppress(Exception):  # the push is done; this only reports
            result["coop_info"].update(repo.coop.get_metadata(repo.uuid))
    return result


def _make_sure_git_has_coops_version(repo: _SharedRepo) -> None:
    sent = "nothing was sent"
    try:
        answer = repo.catch_up()
        try:
            repo.fetch()
        except _EmptyRepo:
            if answer.get("status") != "no_commits":
                raise
            # The first push reached Coop but not git: there is nothing to cover.
            repo.push()
            sent = "nothing was sent to Coop"
            answer = repo.catch_up()
            repo.fetch()
        if repo.confirmed(answer):
            return
    except CatchUpError:
        raise
    except Exception as exc:
        repo.problem = f"The git repo could not be read: {exc} {repo.problem}"
    raise CatchUpError(
        "Coop has a newer version of this survey, and it is not sure that the survey's "
        f"git repo has it, so {sent}. Your version is saved in {repo.git.path}. "
        f"{repo.problem}"
    )
