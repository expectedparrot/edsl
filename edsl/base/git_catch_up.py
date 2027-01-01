"""A survey with a shared git repo gets Coop's changes only through that repo.

Coop is asked to bring the repo up to date (the catch-up route), then the copy
fast-forwards from it. Coop's version is never committed here, so a copy with no
work of its own can always pull. A push goes to git first, then to Coop. Opening
a copy does what a pull does when Coop has moved, and never fails because of it.

This is for a *covered* copy: a Survey package on ``main`` whose ``origin`` is
named after the uuid in its ``coop_info.json``. For any other package ``pull``
and ``push`` return None, and the caller does what it does for every type.
"""

from __future__ import annotations

import contextlib
import copy
import json
import re
import shlex
import subprocess
import warnings
from typing import Any, Mapping, Optional
from uuid import UUID

from edsl.base import git_package as gitpkg

BRANCH = "main"
TRACKING_REF = f"refs/remotes/{gitpkg.REMOTE_NAME}/{BRANCH}"

# Time limits in seconds. The route may take over a minute and a half, so the
# check before a push waits for it. The route leaves the reserve to git.
OPEN_LIMIT = 10
SYNC_LIMIT = 30
PUSH_LIMIT = 100
GIT_RESERVE = 10


class OtherAddress(Exception):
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


def covered_uuid(git) -> Optional[str]:
    """The survey's uuid if the copy is covered. Read from the package alone,
    without network."""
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


@contextlib.contextmanager
def _coop_requests(seconds: Optional[float] = None):
    """Coop requests that ask nothing. The limit is for them and for git together."""
    from edsl.coop.coop import noninteractive_requests, request_deadline

    limit = contextlib.nullcontext() if seconds is None else request_deadline(seconds)
    with noninteractive_requests(), limit:
        yield


def _stored_form(survey: Mapping[str, Any]) -> str:
    """A survey's JSON without what Coop's copy and a package write differently:
    the version and class names, nulls, and the order of the keys. It is
    compared as it is: a question built from it can lose constraints."""

    def bare(item: Mapping[str, Any]) -> dict:
        names = ("edsl_version", "edsl_class_name")
        return {k: v for k, v in item.items() if k not in names and v is not None}

    questions = [bare(question) for question in survey["questions"]]
    return json.dumps({**bare(survey), "questions": questions}, sort_keys=True)


def _warn(message: str) -> str:
    # Not warnings.warn(): Python shows the same text only once per process. No
    # line of source is printed for line 0.
    warnings.warn_explicit(message, UserWarning, __file__, 0)
    return message


def _ask_git(path, *args: str) -> Optional[str]:
    """The answer of a local git question; None when it is no."""
    answer = subprocess.run(
        ["git", "-C", str(path), *args], text=True, capture_output=True
    )
    return answer.stdout.strip() if answer.returncode == 0 else None


def _contains(path, commit: str, ref: str) -> bool:
    return _ask_git(path, "merge-base", "--is-ancestor", commit, ref) is not None


def _has_own_work(path) -> bool:
    return not _contains(path, "HEAD", TRACKING_REF) or bool(gitpkg.status_lines(path))


class _SharedRepo:
    """One pull or push of a covered copy, with one Coop server.

    Making it asks Coop for the survey's metadata, so ``time`` is always read
    before the route is called, and checks ``origin``: the package's own files
    prove nothing, so only Coop's answer decides where git and the key go.
    """

    def __init__(self, git, expected_parrot_url: Optional[str]) -> None:
        from edsl.coop import Coop

        self.git = git
        self.path = git._bound_worktree_path()
        self.uuid = covered_uuid(git)
        self.problem = ""
        self.coop = Coop(url=expected_parrot_url)
        self.metadata = dict(self.coop.get_metadata(self.uuid))
        if self.metadata.get("uuid") != self.uuid:
            raise ValueError("Coop answered about another object.")
        self.time = self.metadata.get("last_updated_ts")
        last_synced = git._last_synced_time(git._read_coop_info())
        self.moved = self.time is not None and self.time != last_synced

        response = self.coop._send_server_request(uri="api/v0/git-repos", method="GET")
        self.coop._resolve_server_response(response)
        server_url = response.json().get("server_url")
        if not server_url:
            raise ValueError("Coop did not name its git server.")
        self.address = gitpkg._origin_url(self.path)
        expected = (
            re.escape(server_url.rstrip("/"))
            + r"/(?!\.+/)[^/?#@%\\\s\"']+/"
            + re.escape(f"obj-{self.uuid}.git")
        )
        if not re.fullmatch(expected, self.address):
            raise OtherAddress
        # Git takes the longest rewrite rule that fits, so these two keep the
        # address as it is, unless a rule for the whole address came first.
        self.as_it_is = (
            "-c", f"url.{self.address}.insteadOf={self.address}",
            "-c", f"url.{self.address}.pushInsteadOf={self.address}",
        )
        for push in ([], ["--push"]):
            used = self._ask_git(
                *self.as_it_is, "remote", "get-url", *push, gitpkg.REMOTE_NAME
            )
            if used != self.address:
                raise OtherAddress
        if self._ask_git("symbolic-ref", "--quiet", TRACKING_REF):
            # A fetch or push would write to the branch it stands for.
            gitpkg.git(self.path, "symbolic-ref", "--delete", TRACKING_REF)

    # --- git ---

    def _remote_git(self, *args: str) -> None:
        """Run git against the checked address: with this server's key and no
        other, no redirects and no password prompt."""
        from edsl.coop.coop import time_left

        key = getattr(self.coop, "api_key", None)
        env = gitpkg.http_auth_git_env(self.address, key) if key else {}
        gitpkg.git(
            self.path,
            "-c", "credential.helper=",
            "-c", "http.followRedirects=false",
            *self.as_it_is,
            *args,
            env={"GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "", **env},
            timeout=time_left(),
        )

    def fetch(self) -> None:
        refspec = f"+refs/heads/{BRANCH}:{TRACKING_REF}"
        self._remote_git("fetch", "--no-tags", self.address, refspec)

    def push(self, commit: str) -> None:
        try:
            self._remote_git("push", self.address, f"{commit}:refs/heads/{BRANCH}")
        except gitpkg.GitPackageError as exc:
            with contextlib.suppress(gitpkg.GitPackageError):
                self.fetch()
            self.stop_if_repo_is_ahead(commit)
            raise CatchUpError(
                f"The git push failed, so Coop was not changed either. Your version is "
                f"saved in {self.git.path}; push again.\n{exc}"
            ) from exc
        try:
            gitpkg.git(self.path, "update-ref", TRACKING_REF, commit)
            self.git._pack_archive()
        except Exception as exc:
            raise CatchUpError(
                "The survey's git repo has your version, but Coop does not yet: "
                f"{self.git.path} could not be written. Push again to finish.\n{exc}"
            ) from exc

    def _ask_git(self, *args: str) -> Optional[str]:
        """The answer of a local git question; None when it is no."""
        return _ask_git(self.path, *args)

    def contains(self, commit: str, ref: str) -> bool:
        """Whether ``ref`` contains ``commit``; False when either is missing."""
        return _contains(self.path, commit, ref)

    def tracked(self) -> Optional[str]:
        """The repo's newest commit as of the last fetch or push."""
        return self._ask_git("rev-parse", "--verify", "--quiet", TRACKING_REF)

    def has_own_work(self) -> bool:
        return _has_own_work(self.path)

    def stop_if_repo_is_ahead(self, commit: str) -> None:
        """Never fast-forward in a push: after a half-finished push that could
        quietly swap the person's edit for an older survey."""
        tracked = self.tracked()
        if tracked is None or self.contains(tracked, commit):
            return
        if not self.contains(commit, TRACKING_REF):
            raise CatchUpError(self.work_on_both_sides())
        file = shlex.quote(str(self.git.path))
        raise CatchUpError(
            "The survey's git repo has newer commits, so nothing was sent to Coop. "
            f"Run `ep pull {file}`. Before you push again, check that your change is "
            "still in it: if an earlier push did not finish, an older version can be on "
            f"top. This copy is at commit {commit[:12]}, and `ep surveys diff {file} --from-ref "
            f"{commit[:12]}` shows what changed since. In Python, "
            f"`survey.git.restore('{commit[:12]}')` brings it back."
        )

    def forward(self) -> dict:
        """Fast-forward the file and the object to the fetched commit."""
        git = self.git
        head = target = gitpkg.head_commit(self.path)
        if not self.contains(TRACKING_REF, "HEAD"):
            if self.has_own_work():
                raise CatchUpError(self.work_on_both_sides())
            target = self.tracked()
            if not self._is_a_copy_of_this_survey(target):
                raise CatchUpError(
                    "The newest commit in the survey's git repo has no Coop info for "
                    "this survey, or holds something that is not a plain file, so "
                    f"{git.path} was left as it is."
                )
        loaded = git._load_from_worktree(target)
        if target == head:
            git._pack_archive()
        else:
            gitpkg.git(
                self.path, "merge", "-q", "--ff-only", "--no-overwrite-ignore", target
            )
            try:
                git._pack_archive()
            except BaseException:
                gitpkg.git(self.path, "reset", "-q", "--hard", head)
                raise
        git._spec.refresh(git._instance, loaded)
        git._copy_loaded_accessor_state(loaded)
        git.commit = target
        if target == head:
            return self.report("unchanged", "no changes", target)
        return self.report("ok", f"pulled {BRANCH} from {gitpkg.REMOTE_NAME}", target)

    def _is_a_copy_of_this_survey(self, commit: str) -> bool:
        try:
            info = gitpkg.read_json_at_ref(self.path, "coop_info.json", commit)
            named = str(UUID(str(info["uuid"]))) == self.uuid
        except (gitpkg.GitPackageError, KeyError, TypeError, ValueError):
            return False
        return named and gitpkg.holds_only_plain_files(self.path, commit)

    def report(self, status: str, message: str, commit: str) -> dict:
        return {
            "status": status,
            "path": str(self.git.path),
            "commit": commit,
            "branch": BRANCH,
            "remote": gitpkg.REMOTE_NAME,
            "remote_url": self.address,
            "message": message,
        }

    def work_on_both_sides(self) -> str:
        file = shlex.quote(str(self.git.path))
        names = (f".backup{n}.ep" for n in ("", *range(2, 10000)))
        unused = (self.git.path.with_suffix(name) for name in names)
        backup = shlex.quote(str(next(path for path in unused if not path.exists())))
        base = self._ask_git("merge-base", "HEAD", TRACKING_REF)
        since = f" --from-ref {base[:12]}" if base else ""
        return (
            f"There is work on both sides: {self.git.path} has changes the survey's git "
            "repo lacks, and the repo has newer commits. Your copy was left as it is. "
            "To combine them:\n"
            f"1. Move your copy aside: `mv -n {file} {backup}`.\n"
            f"2. Get a fresh one: `ep clone {shlex.quote(self.address)} --path {file}`.\n"
            f"3. Make your change again in it. `ep surveys diff {backup}{since}` shows "
            "it, except review comments.\n"
            f"4. Run `ep push {file}`."
        )

    # --- Coop ---

    def catch_up(self) -> dict:
        """Ask Coop to put its version in the repo. Its answer, or {} with the
        reason in ``problem``."""
        from edsl.coop.coop import request_deadline, time_left

        try:
            with request_deadline(time_left() - GIT_RESERVE):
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
        from edsl.surveys.survey_git import _read_survey_dict_at_ref

        head = str(answer.get("head_sha"))
        if (
            answer.get("status") in ("in_sync", "committed")
            and re.fullmatch("[0-9a-f]{40,64}", head)
            and self.contains(head, TRACKING_REF)
        ):
            return True
        try:
            on_coop = self.coop.pull(self.uuid, "survey", raw=True)
            in_git = _read_survey_dict_at_ref(self.path, TRACKING_REF)
            return _stored_form(on_coop) == _stored_form(in_git)
        except Exception:
            return False


def update_on_open(git) -> None:
    """Opening a covered copy: one request to Coop, and a pull if Coop moved. The
    copy opens whatever happens, and one with work of its own stays as it is."""
    from edsl.coop import Coop

    try:
        with _coop_requests(OPEN_LIMIT):
            coop_time = Coop().get_metadata(covered_uuid(git)).get("last_updated_ts")
    except Exception as exc:
        _warn(f"Coop could not be asked for a newer version of {git.path}: {exc}")
        return
    if coop_time in (None, git._last_synced_time(git._read_coop_info())):
        return
    problem = ""
    try:
        if _has_own_work(git.worktree_path):
            _warn_of_own_work(git)
            return
        if pull(git) is not None:
            return
    except Exception as exc:
        problem = f" It was not brought up to date: {exc}"
    _warn(
        f"Coop may have a newer version than {git.path}. To get it, run "
        f"`ep pull {shlex.quote(str(git.path))}`.{problem}"
    )


def _warn_of_own_work(git) -> str:
    return _warn(
        f"Coop may have a newer version than {git.path}, which has changes of its own "
        f"and was left as it is. Run `ep push {shlex.quote(str(git.path))}`: it goes "
        "through, or says how to combine the two."
    )


def pull(git, expected_parrot_url: Optional[str] = None) -> Optional[dict]:
    """Bring a covered copy up to date. None, with nothing done, for any other.
    If Coop may have a newer version, the result says so in ``warning``."""
    if covered_uuid(git) is None:
        return None
    with _coop_requests(SYNC_LIMIT):
        try:
            repo = _SharedRepo(git, expected_parrot_url)
        except OtherAddress:
            return None
        except Exception as exc:
            repo, problem = None, exc
        if git._edited():
            raise CatchUpError(
                f"This survey has changes that are not saved in {git.path}, so nothing "
                "was pulled. Save it, or load the file again, then pull."
            )
        if repo is None:
            warning = _warn(
                f"Coop could not be asked for a newer version of {git.path}: {problem}"
            )
            return {
                "status": "unchanged",
                "path": str(git.path),
                "message": "not checked",
                "warning": warning,
            }
        if not repo.moved or repo.has_own_work():
            repo.fetch()
            if not repo.moved or repo.has_own_work():
                info = repo.forward()
                if repo.moved:
                    info["warning"] = _warn_of_own_work(git)
                return info
        answer = repo.catch_up()
        try:
            repo.fetch()
        except gitpkg.GitPackageError as exc:
            # What the copy has of the repo came inside the package: it proves nothing.
            repo.problem = f"The git repo could not be read: {exc}"
            confirmed = False
            info = repo.report("unchanged", "no changes", gitpkg.head_commit(repo.path))
        else:
            confirmed, info = repo.confirmed(answer), repo.forward()
        if confirmed:
            git._record_coop_sync_time(repo.time)
        else:
            info["warning"] = _warn(
                f"Coop may have a newer version than {git.path}. {repo.problem}"
            )
        return info


def push(
    git, saved: dict, details: Mapping[str, Any], expected_parrot_url: Optional[str] = None
) -> Optional[dict]:
    """Push a covered copy that was just saved: to git, then to Coop. None, with
    nothing sent, for any other.

    Nothing is sent until it is sure that git has Coop's version. The survey and
    its commit are fixed here, whatever happens to the object meanwhile. Its file is
    not: a save during the push can move the object to another checkout, and
    writing the old one back would undo that save.
    """
    if covered_uuid(git) is None:
        return None
    commit, survey = saved["commit"], copy.deepcopy(git._instance)
    details = {key: value for key, value in details.items() if value is not None}
    with _coop_requests(PUSH_LIMIT):
        try:
            repo = _SharedRepo(git, expected_parrot_url)
        except OtherAddress:
            git._coop_pull_if_remote_updated(expected_parrot_url=expected_parrot_url)
            return None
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
        _stop_if_commit_is_incomplete(repo, commit, survey)
        if repo.moved:
            _make_sure_git_has_coops_version(repo, commit)
        repo.stop_if_repo_is_ahead(commit)
        if repo.moved and not git._record_coop_sync_time(repo.time):
            raise CatchUpError(
                f"{git.path} could not be written, so nothing was sent to Coop. Push again."
            )
    coop_info = {**(git._read_coop_info() or {}), **repo.metadata}
    with _coop_requests(PUSH_LIMIT):
        repo.push(commit)
    for changed in ("alias_url", "last_updated_ts"):
        coop_info.pop(changed, None)
    left = ["the survey itself", *(f"--{name}" for name in details)]
    done = repo.report("ok", f"pushed {BRANCH} to {gitpkg.REMOTE_NAME}", commit)
    result = {
        **saved,
        "status": done["status"],
        "message": done["message"],
        "coop_info": coop_info,
        "git": done,
    }
    with _coop_requests():
        try:
            # The content first: after a failure Coop's time must not have moved,
            # or the next push would let Coop's old survey cover the new one.
            repo.coop.patch(url_or_uuid=repo.uuid, value=survey, git_repo=True)
            left.pop(0)
            if details:
                repo.coop.patch(url_or_uuid=repo.uuid, **details)
        except Exception as exc:
            raise CoopStepError(result, left, exc) from exc
    result["coop_info"].update(details)
    # The push is done. Coop's new time may belong to somebody else's save, so it
    # is recorded only if git's newest commit is this one and has Coop's version.
    with contextlib.suppress(Exception), _coop_requests(SYNC_LIMIT):
        result["coop_info"].update(repo.coop.get_metadata(repo.uuid))
        answer = repo.catch_up()
        repo.fetch()
        if repo.tracked() == commit and repo.confirmed(answer):
            git._record_coop_sync_time(result["coop_info"]["last_updated_ts"])
    return result


def _stop_if_commit_is_incomplete(repo: _SharedRepo, commit: str, survey) -> None:
    """What goes to git must be the survey that then goes to Coop."""
    from edsl.surveys.survey_git import _read_survey_dict_at_ref

    try:
        # Through JSON, which has text keys. Coop takes no infinite numbers.
        going_to_coop = json.loads(
            json.dumps(survey.to_dict(add_edsl_version=False), allow_nan=False)
        )
    except ValueError as exc:
        raise CatchUpError(
            f"Coop cannot store this survey, so nothing was sent: {exc}"
        ) from exc
    in_git = _read_survey_dict_at_ref(repo.path, commit)
    if _stored_form(in_git) != _stored_form(going_to_coop):
        raise CatchUpError(
            f"The last commit in {repo.git.path} does not hold the whole survey, so "
            "nothing was sent."
        )


def _make_sure_git_has_coops_version(repo: _SharedRepo, commit: str) -> None:
    sent = "nothing was sent"
    answer = repo.catch_up()
    if answer.get("status") == "no_commits":
        # The first push reached Coop but not git: there is nothing to cover.
        repo.push(commit)
        sent = "nothing was sent to Coop"
        answer = repo.catch_up()
    try:
        repo.fetch()
        if repo.confirmed(answer):
            return
    except gitpkg.GitPackageError as exc:
        repo.problem = f"The git repo could not be read: {exc} {repo.problem}"
    raise CatchUpError(
        "Coop has a newer version of this survey, and it is not sure that the survey's "
        f"git repo has it, so {sent}. Your version is saved in {repo.git.path}. "
        f"{repo.problem}"
    )
