"""ep push/clone/pull/log/delete with a package's obj-<uuid> git repo."""

import json
import shutil
import subprocess
import uuid
from pathlib import Path

import pytest
from click.testing import CliRunner

import edsl.__main__ as cli_module
from edsl import Survey
from edsl.base import git_package as gitpkg

pytestmark = pytest.mark.skipif(
    shutil.which("git") is None, reason="package tests require git"
)


class FakeResponse:
    def __init__(self, status_code=200, body=None):
        self.status_code = status_code
        self._body = body or {}

    def json(self):
        return self._body


@pytest.fixture
def git_host(tmp_path):
    """Where Coop's file:// repos live, under ``host/tester``."""
    return tmp_path / "host"


def _repo(git_host: Path, object_uuid: str) -> Path:
    return git_host / "tester" / f"obj-{object_uuid}.git"


@pytest.fixture
def coop(monkeypatch, git_host):
    """Coop as the CLI sees it. It picks a new uuid per object, whose repo
    exists unless ``make_repo`` is off; its metadata reports ``last_updated_ts``
    once set; ``calls`` records what it was asked."""
    calls = {
        "push": [], "requests": [], "deleted": [], "make_repo": True,
        "last_updated_ts": None,
    }
    repos = []

    def remote(object_uuid):
        return {"git_remote_url": f"file://{_repo(git_host, object_uuid)}"}

    def fake_push(self, **kwargs):
        assert "uuid" not in kwargs and kwargs["git_repo"] is True
        object_uuid = str(uuid.uuid4())
        calls["push"].append(object_uuid)
        if calls["make_repo"]:
            repo = _repo(git_host, object_uuid)
            repo.parent.mkdir(parents=True, exist_ok=True)
            subprocess.run(["git", "init", "-q", "--bare", str(repo)], check=True)
        return {"uuid": object_uuid, "owner_username": "tester", **remote(object_uuid)}

    class FakeCoop:
        def __init__(self, url=None):
            pass

        def get_metadata(self, url_or_uuid):
            metadata = {"uuid": str(url_or_uuid), "owner_username": "tester"}
            if calls["last_updated_ts"]:
                metadata["last_updated_ts"] = calls["last_updated_ts"]
            return metadata

        def get(self, url_or_uuid):
            return Survey.example()

        def patch(self, url_or_uuid, **kwargs):
            return {"uuid": str(url_or_uuid), **remote(url_or_uuid)}

        def delete(self, url_or_uuid):
            calls["deleted"].append(str(url_or_uuid))
            return {"deleted": True}

        def _send_server_request(self, uri, method, **kwargs):
            calls["requests"].append((method, uri))
            if method == "GET":
                return FakeResponse(body={"objects": repos})
            return FakeResponse(body={"deleted": True})

        def _resolve_server_response(self, response):
            pass

    import edsl.coop as coop_module

    monkeypatch.setattr(Survey, "push", fake_push)
    monkeypatch.setattr(coop_module, "Coop", FakeCoop)
    calls["repos"] = repos
    return calls


def _ep(*args):
    result = CliRunner().invoke(cli_module.app, [str(arg) for arg in args])
    return result.exit_code, json.loads(result.output)


def _saved_package(tmp_path: Path) -> Path:
    package_path = tmp_path / "survey.ep"
    Survey.example().git.save(package_path)
    return package_path


def _pushed_package(tmp_path: Path, coop, git_host: Path):
    """A saved and pushed .ep, the uuid Coop gave it, and its repo."""
    package_path = _saved_package(tmp_path)
    code, out = _ep("push", package_path)
    assert code == 0, out
    object_uuid = coop["push"][-1]
    return package_path, object_uuid, _repo(git_host, object_uuid)


def _head(repo: Path) -> str:
    return gitpkg.git(repo, "rev-parse", "HEAD", capture=True).strip()


def test_push_goes_to_coop_then_to_the_repo_coops_uuid_names(tmp_path, coop, git_host):
    package_path = _saved_package(tmp_path)

    code, out = _ep("push", package_path)

    assert code == 0, out
    object_uuid = coop["push"][0]
    repo = _repo(git_host, object_uuid)
    assert out["data"]["coop_info"]["uuid"] == object_uuid
    assert out["data"]["remote_url"] == f"file://{repo}"
    assert _head(repo) == out["data"]["commit"]
    assert gitpkg.read_manifest_file(Survey.git.load(package_path).git.worktree_path)[
        "object_uuid"
    ] == object_uuid


def test_push_reports_a_failed_git_push(tmp_path, coop, git_host):
    coop["make_repo"] = False
    package_path = _saved_package(tmp_path)

    code, out = _ep("push", package_path)

    assert code == cli_module.EXIT_REMOTE
    assert out["error"]["code"] == "GIT_PUSH_ERROR"
    assert out["error"]["details"][0]["coop_info"]["uuid"] == coop["push"][0]


def test_clone_a_remote_url_adds_no_commit(tmp_path, coop, git_host):
    package_path, object_uuid, repo = _pushed_package(tmp_path, coop, git_host)

    code, out = _ep("clone", f"file://{repo}", "--path", tmp_path / "copy.ep")

    assert code == 0, out
    assert out["data"]["operation"] == "git"
    assert out["data"]["commit"] == _head(repo)
    assert out["data"]["remote_url"] == f"file://{repo}"
    assert out["data"]["coop_info"]["uuid"] == object_uuid
    assert Survey.git.load(tmp_path / "copy.ep") == Survey.example()


def test_clone_a_uuid_uses_your_repo(tmp_path, coop, git_host):
    package_path, object_uuid, repo = _pushed_package(tmp_path, coop, git_host)
    coop["repos"].append({"uuid": object_uuid, "remote_url": f"file://{repo}"})

    code, out = _ep("clone", object_uuid, "--path", tmp_path / "copy.ep")

    assert code == 0, out
    assert out["data"]["operation"] == "git"
    assert out["data"]["commit"] == _head(repo)


def _pushed_with_an_empty_repo(tmp_path, coop, git_host):
    """An object on Coop whose git push failed, leaving its repo empty."""
    coop["make_repo"] = False
    _ep("push", _saved_package(tmp_path))
    object_uuid = coop["push"][-1]
    repo = _repo(git_host, object_uuid)
    repo.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", "--bare", str(repo)], check=True)
    coop["repos"].append({"uuid": object_uuid, "remote_url": f"file://{repo}"})
    return object_uuid, repo


def test_clone_a_uuid_whose_repo_is_empty_fetches_from_coop(tmp_path, coop, git_host):
    object_uuid, _ = _pushed_with_an_empty_repo(tmp_path, coop, git_host)

    code, out = _ep("clone", object_uuid, "--path", tmp_path / "copy.ep")

    assert code == 0, out
    assert out["data"]["operation"] == "coop"
    assert Survey.git.load(tmp_path / "copy.ep") == Survey.example()


def test_clone_an_empty_repo_url_writes_nothing(tmp_path, coop, git_host):
    object_uuid, repo = _pushed_with_an_empty_repo(tmp_path, coop, git_host)

    code, out = _ep("clone", f"file://{repo}", "--path", tmp_path / "copy.ep")

    assert code == cli_module.EXIT_NOT_FOUND
    assert out["error"]["code"] == "EMPTY_REPO"
    assert object_uuid in out["error"]["suggestion"]
    assert not (tmp_path / "copy.ep").exists()


def test_pull_fast_forwards_from_origin(tmp_path, coop, git_host):
    package_path, object_uuid, repo = _pushed_package(tmp_path, coop, git_host)
    _ep("clone", f"file://{repo}", "--path", tmp_path / "copy.ep")
    survey = Survey.git.load(package_path)
    survey.name = "renamed"
    survey.git.save(message="rename")
    _ep("push", package_path)

    code, out = _ep("pull", tmp_path / "copy.ep")

    assert code == 0, out
    assert out["data"]["operation"] == "updated"
    assert out["data"]["commit"] == _head(repo)


def _coop_has_a_newer_version(monkeypatch, coop, survey):
    coop["last_updated_ts"] = "2026-11-19T12:00:00+00:00"
    monkeypatch.setattr(
        Survey, "pull", classmethod(lambda cls, url_or_uuid, expected_parrot_url=None: survey)
    )


def test_clone_adds_no_commit_when_coop_is_newer(tmp_path, coop, git_host, monkeypatch):
    _, _, repo = _pushed_package(tmp_path, coop, git_host)
    renamed = Survey.example()
    renamed.name = "renamed on coop"
    _coop_has_a_newer_version(monkeypatch, coop, renamed)

    code, out = _ep("clone", f"file://{repo}", "--path", tmp_path / "copy.ep")

    assert code == 0, out
    worktree = gitpkg.unpack_package_archive(tmp_path / "copy.ep", package_suffix=".ep")
    assert gitpkg.head_commit(worktree) == _head(repo)


def test_pull_fast_forwards_before_syncing_a_newer_coop_version(
    tmp_path, coop, git_host, monkeypatch
):
    package_path, _, repo = _pushed_package(tmp_path, coop, git_host)
    _ep("clone", f"file://{repo}", "--path", tmp_path / "copy.ep")
    survey = Survey.git.load(package_path)
    survey.name = "renamed"
    survey.git.save(message="rename")
    _ep("push", package_path)
    _coop_has_a_newer_version(monkeypatch, coop, survey)

    code, out = _ep("pull", tmp_path / "copy.ep")

    assert code == 0, out
    assert out["data"]["git"]["commit"] == _head(repo)
    assert out["data"]["result"] is not None


def test_log(tmp_path, coop, git_host):
    package_path, _, _ = _pushed_package(tmp_path, coop, git_host)

    code, out = _ep("log", package_path, "-n", "1", "--oneline")

    assert code == 0, out
    assert len(out["data"]["commits"]) == 1
    assert out["data"]["commits"][0].endswith("Push survey.ep to Expected Parrot")


def test_delete_a_pushed_package_deletes_its_coop_object(tmp_path, coop, git_host):
    package_path, object_uuid, _ = _pushed_package(tmp_path, coop, git_host)

    code, out = _ep("delete", package_path, "--yes")

    assert code == 0, out
    assert coop["deleted"] == [object_uuid]


def _editor_saves(tmp_path, repo, coop, monkeypatch, name, updated):
    """What the collaborative editor does when someone saves in it: a commit on
    the object's repo that leaves ``coop_info.json`` alone, and a new update
    time on Coop."""
    editor_copy = tmp_path / f"editor-{name}.ep"
    _ep("clone", f"file://{repo}", "--path", editor_copy)
    survey = Survey.git.load(editor_copy, sync_coop=False)
    survey.name = name
    survey.git.save(message=f"editor: {name}", sync_coop=False)
    survey.git.push(remote=gitpkg.REMOTE_NAME)
    coop["last_updated_ts"] = updated
    monkeypatch.setattr(
        Survey, "pull", classmethod(lambda cls, url_or_uuid, expected_parrot_url=None: survey)
    )


def test_pull_keeps_working_after_each_editor_save(tmp_path, coop, git_host, monkeypatch):
    package_path, _, repo = _pushed_package(tmp_path, coop, git_host)

    for number, name in enumerate(["first", "second", "third"]):
        _editor_saves(
            tmp_path, repo, coop, monkeypatch, name, f"2026-12-15T0{number}:00:00+00:00"
        )

        code, out = _ep("pull", package_path)

        assert code == 0, out
        assert out["data"]["operation"] == "updated"
        assert out["data"]["git"]["commit"] == _head(repo)
        assert Survey.git.load(package_path, sync_coop=False).name == name


def _worktree(package_path: Path) -> Path:
    return gitpkg.unpack_package_archive(package_path, package_suffix=".ep")


def _messages(package_path: Path) -> list[str]:
    """Full commit messages, newest first."""
    log = gitpkg.git(_worktree(package_path), "log", "--format=%B%x00", capture=True)
    return [message.strip() for message in log.split("\x00") if message.strip()]


def test_a_coop_sync_commit_is_marked_and_ep_log_shows_only_its_subject(
    tmp_path, coop, git_host, monkeypatch
):
    package_path, _, repo = _pushed_package(tmp_path, coop, git_host)
    _editor_saves(tmp_path, repo, coop, monkeypatch, "first", "2026-12-15T00:00:00+00:00")

    code, out = _ep("pull", package_path)

    assert code == 0, out
    assert _messages(package_path)[0] == (
        f"Pull survey.ep from Expected Parrot\n\n{gitpkg.COOP_SYNC_TRAILER}"
    )
    assert out["data"]["result"]["message"] == "Pull survey.ep from Expected Parrot"
    worktree = _worktree(package_path)
    assert gitpkg.is_coop_sync_commit(worktree, "HEAD")
    assert not gitpkg.is_coop_sync_commit(worktree, "HEAD~1")
    _, log = _ep("log", package_path)
    assert log["data"]["commits"][0]["message"] == "Pull survey.ep from Expected Parrot"


def test_pull_leaves_the_coop_sync_commits_reachable(tmp_path, coop, git_host, monkeypatch):
    package_path, _, repo = _pushed_package(tmp_path, coop, git_host)
    _editor_saves(tmp_path, repo, coop, monkeypatch, "first", "2026-12-15T00:00:00+00:00")
    _ep("pull", package_path)
    sync_commit = gitpkg.head_commit(_worktree(package_path))
    _editor_saves(tmp_path, repo, coop, monkeypatch, "second", "2026-12-15T01:00:00+00:00")

    code, out = _ep("pull", package_path)

    assert code == 0, out
    worktree = _worktree(package_path)
    assert out["data"]["git"]["commit"] == _head(repo)
    backup = f"{gitpkg.COOP_SYNC_BACKUP_REF_PREFIX}{sync_commit}"
    assert gitpkg.git(worktree, "rev-parse", backup, capture=True).strip() == sync_commit
    ancestors = gitpkg.git(worktree, "rev-list", "HEAD", capture=True).split()
    assert sync_commit not in ancestors and _head(repo) in ancestors


def test_pull_does_not_step_past_a_sync_commit_made_before_the_trailer(
    tmp_path, coop, git_host, monkeypatch
):
    """Such a commit took in whatever sat uncommitted in the package, so it is
    treated as the owner's: one clear refusal, after which a fresh clone works."""
    package_path, _, repo = _pushed_package(tmp_path, coop, git_host)
    _editor_saves(tmp_path, repo, coop, monkeypatch, "first", "2026-12-15T00:00:00+00:00")
    _ep("pull", package_path)
    # As an earlier edsl left it: the same commit, without the trailer.
    survey = Survey.git.load(package_path, sync_coop=False)
    gitpkg.git(
        survey.git.worktree_path, "-c", "user.name=EDSL", "-c", "user.email=edsl@example.invalid",
        "commit", "--amend", "-m", "Pull survey.ep from Expected Parrot",
    )
    survey.git._pack_archive()
    before = gitpkg.head_commit(_worktree(package_path))
    _editor_saves(tmp_path, repo, coop, monkeypatch, "second", "2026-12-15T01:00:00+00:00")

    code, out = _ep("pull", package_path)

    assert code != 0
    assert "not marked as copies" in out["error"]["message"]
    assert gitpkg.head_commit(_worktree(package_path)) == before


@pytest.mark.parametrize("own_commit_first", [True, False])
def test_pull_refuses_when_the_package_has_commits_of_its_own(
    tmp_path, coop, git_host, monkeypatch, own_commit_first
):
    package_path, _, repo = _pushed_package(tmp_path, coop, git_host)

    def own_commit():
        survey = Survey.git.load(package_path, sync_coop=False)
        survey.name = "mine"
        survey.git.save(message="my own change", sync_coop=False)

    def sync_commit():
        _editor_saves(tmp_path, repo, coop, monkeypatch, "first", "2026-12-15T00:00:00+00:00")
        _ep("pull", package_path)

    if own_commit_first:
        # An own commit with a sync commit on top of it (Coop newer, repo not).
        own_commit()
        newer = Survey.example()
        newer.name = "on coop"
        _coop_has_a_newer_version(monkeypatch, coop, newer)
        code, out = _ep("pull", package_path)
        assert code == 0 and out["data"]["result"] is not None, out
        _editor_saves(tmp_path, repo, coop, monkeypatch, "first", "2026-12-15T00:00:00+00:00")
    else:
        sync_commit()
        own_commit()
        _editor_saves(tmp_path, repo, coop, monkeypatch, "second", "2026-12-15T01:00:00+00:00")
    name_before = Survey.git.load(package_path, sync_coop=False).name
    before = gitpkg.head_commit(_worktree(package_path))

    code, out = _ep("pull", package_path)

    assert code != 0
    assert "have each changed" in out["error"]["message"]
    assert "1 commit(s) that origin does not have" in out["error"]["message"]
    assert gitpkg.head_commit(_worktree(package_path)) == before
    assert Survey.git.load(package_path, sync_coop=False).name == name_before
    worktree = _worktree(package_path)
    assert "my own change" in gitpkg.git(worktree, "log", "--format=%s", capture=True)


def test_pull_reports_an_unreadable_remote_as_before(tmp_path, coop, git_host, monkeypatch):
    package_path, _, repo = _pushed_package(tmp_path, coop, git_host)
    _editor_saves(tmp_path, repo, coop, monkeypatch, "first", "2026-12-15T00:00:00+00:00")
    _ep("pull", package_path)
    before = gitpkg.head_commit(_worktree(package_path))
    shutil.rmtree(repo)

    code, out = _ep("pull", package_path)

    assert code != 0
    assert "git pull --ff-only" in out["error"]["message"]
    assert gitpkg.head_commit(_worktree(package_path)) == before


def test_pull_when_coop_was_ahead_of_the_repo(tmp_path, coop, git_host, monkeypatch):
    """The editor saves to Coop at once and to the repo a little later: a pull in
    between copies the new version from Coop, and the repo's commit follows."""
    package_path, _, repo = _pushed_package(tmp_path, coop, git_host)
    edited = Survey.example()
    edited.name = "first"
    _coop_has_a_newer_version(monkeypatch, coop, edited)
    code, out = _ep("pull", package_path)
    assert code == 0, out
    assert Survey.git.load(package_path, sync_coop=False).name == "first"

    _editor_saves(tmp_path, repo, coop, monkeypatch, "first", coop["last_updated_ts"])
    code, out = _ep("pull", package_path)

    assert code == 0, out
    assert Survey.git.load(package_path, sync_coop=False).name == "first"
    assert _head(repo) in gitpkg.git(
        _worktree(package_path), "rev-list", "HEAD", capture=True
    ).split()


def test_the_recovery_fetch_gets_auth_of_its_own(tmp_path, coop, git_host, monkeypatch):
    """Auth for an https remote is a config file that the git command it is
    passed to deletes, so the fetch must not be handed the pull's."""
    package_path, _, repo = _pushed_package(tmp_path, coop, git_host)
    _editor_saves(tmp_path, repo, coop, monkeypatch, "first", "2026-12-15T00:00:00+00:00")
    _ep("pull", package_path)
    _editor_saves(tmp_path, repo, coop, monkeypatch, "second", "2026-12-15T01:00:00+00:00")

    made, used = [], []
    real_run_git = gitpkg.run_git

    def auth_env(url, token=None):
        config = tmp_path / f"auth-{len(made)}.gitconfig"
        config.write_text("")
        made.append(str(config))
        return {"EDSL_GIT_AUTH_CONFIG": str(config)}

    def run_git(command, *, env=None, **kwargs):
        config = (env or {}).get("EDSL_GIT_AUTH_CONFIG")
        if config:
            assert Path(config).exists(), f"auth already used up: {command}"
            used.append(command[3])
        return real_run_git(command, env=env, **kwargs)

    monkeypatch.setattr(gitpkg, "http_auth_git_env", auth_env)
    monkeypatch.setattr(gitpkg, "run_git", run_git)

    code, out = _ep("pull", package_path)

    assert code == 0, out
    assert used == ["pull", "fetch"]
    assert not any(Path(config).exists() for config in made)


def test_which_commits_count_as_coop_sync_commits(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    gitpkg.git(repo, "init", "-q", "-b", "main")
    made = []

    def commit(message, *extra):
        (repo / "file.txt").write_text(f"{len(made)}\n")
        gitpkg.git(repo, "add", "-A")
        gitpkg.git(
            repo, "-c", "user.name=EDSL", "-c", "user.email=edsl@example.invalid",
            "commit", "-q", "--cleanup=verbatim", "-m", message, *extra,
        )
        made.append(gitpkg.head_commit(repo))
        return made[-1]

    trailer = gitpkg.COOP_SYNC_TRAILER
    root = commit(gitpkg.coop_sync_commit_message("Coop sync Survey"))
    marked = commit(gitpkg.coop_sync_commit_message("any subject at all"))
    crlf = commit(f"subject\r\n\r\n{trailer}  \r\n")
    not_last = commit(f"subject\n\n{trailer}\n\nand then more")
    own = [
        # What edsl called these commits before it wrote the trailer.
        commit("Pull my survey.ep from Expected Parrot"),
        commit("Coop sync Survey"),
        commit("Coop pull AgentList"),
        commit("Coop sync fix for the survey"),
        commit("Pull from Expected Parrot"),
        commit("rename\n\nPull survey.ep from Expected Parrot"),
        commit(f"quote the trailer: {trailer}"),
        # As git writes the message of a squash: the messages it took in, indented.
        commit(
            "Squashed commit of the following:\n\ncommit 1234\n\n    my edit\n\n"
            f"commit 5678\n\n    Coop sync Survey\n\n    {trailer}\n"
        ),
    ]
    gitpkg.git(repo, "checkout", "-q", "-b", "side", root)
    commit("side")
    gitpkg.git(repo, "checkout", "-q", "main")
    gitpkg.git(
        repo, "-c", "user.name=EDSL", "-c", "user.email=edsl@example.invalid",
        "merge", "-q", "--no-ff", "-X", "ours", "side",
        "-m", gitpkg.coop_sync_commit_message("Coop sync Survey"),
    )
    merge = gitpkg.head_commit(repo)

    assert all(gitpkg.is_coop_sync_commit(repo, c) for c in [marked, crlf])
    # A root commit and a merge are never copies of Coop made on top of a pull.
    assert not any(
        gitpkg.is_coop_sync_commit(repo, c) for c in [root, not_last, *own, merge]
    )


def _add_untracked_file(package_path: Path, name: str, text: str) -> None:
    """A file beside the object that git does not track, as a person might add."""
    survey = Survey.git.load(package_path, sync_coop=False)
    (survey.git.worktree_path / name).write_text(text)
    survey.git._pack_archive()


def _hide_untracked_files_from_git_status(monkeypatch) -> None:
    """As ``git config --global status.showUntrackedFiles no`` does."""
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "status.showUntrackedFiles")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "no")


@pytest.mark.parametrize("hidden_from_status", [False, True])
def test_a_sync_commit_that_takes_in_an_uncommitted_file_is_not_marked(
    tmp_path, coop, git_host, monkeypatch, hidden_from_status
):
    package_path, _, repo = _pushed_package(tmp_path, coop, git_host)
    _add_untracked_file(package_path, "review-notes.txt", "For our next meeting.")
    _editor_saves(tmp_path, repo, coop, monkeypatch, "first", "2026-12-15T00:00:00+00:00")
    if hidden_from_status:
        _hide_untracked_files_from_git_status(monkeypatch)

    Survey.git.load(package_path)  # syncs with Coop, committing everything

    worktree = _worktree(package_path)
    assert "review-notes.txt" in gitpkg.git(worktree, "ls-files", capture=True)
    assert _messages(package_path)[0] == "Coop sync Survey"
    assert not gitpkg.is_coop_sync_commit(worktree, "HEAD")
    monkeypatch.delenv("GIT_CONFIG_COUNT", raising=False)
    _editor_saves(tmp_path, repo, coop, monkeypatch, "second", "2026-12-15T01:00:00+00:00")
    code, out = _ep("pull", package_path)
    assert code != 0 and "not marked as copies" in out["error"]["message"], out
    assert (_worktree(package_path) / "review-notes.txt").read_text() == (
        "For our next meeting."
    )


def test_the_recovery_does_not_write_over_an_untracked_file(
    tmp_path, coop, git_host, monkeypatch
):
    """With untracked files hidden from ``git status`` the clean check passes; a
    fast-forward would still stop at the file, and so does the recovery."""
    package_path, _, repo = _pushed_package(tmp_path, coop, git_host)
    _editor_saves(tmp_path, repo, coop, monkeypatch, "first", "2026-12-15T00:00:00+00:00")
    _ep("pull", package_path)
    _add_untracked_file(package_path, "review-notes.txt", "Mine.")
    # Someone else commits a file of the same name to the repo.
    other = tmp_path / "other.ep"
    _ep("clone", f"file://{repo}", "--path", other)
    theirs = Survey.git.load(other, sync_coop=False)
    (theirs.git.worktree_path / "review-notes.txt").write_text("Theirs.")
    gitpkg.git(theirs.git.worktree_path, "add", "-A")
    gitpkg.git(
        theirs.git.worktree_path, "-c", "user.name=EDSL", "-c", "user.email=edsl@example.invalid",
        "commit", "-m", "their notes",
    )
    theirs.git._pack_archive()
    theirs.git.push(remote=gitpkg.REMOTE_NAME)
    before = gitpkg.head_commit(_worktree(package_path))
    _hide_untracked_files_from_git_status(monkeypatch)

    code, out = _ep("pull", package_path)

    assert code != 0, out
    assert "review-notes.txt" in out["error"]["message"]
    worktree = _worktree(package_path)
    assert (worktree / "review-notes.txt").read_text() == "Mine."
    # The refused pull leaves the package file as it was, sync commit and all.
    assert gitpkg.head_commit(worktree) == before


def test_the_recovery_does_not_trust_a_tracking_ref_for_a_deleted_branch(
    tmp_path, coop, git_host, monkeypatch
):
    package_path, _, repo = _pushed_package(tmp_path, coop, git_host)
    _editor_saves(tmp_path, repo, coop, monkeypatch, "first", "2026-12-15T00:00:00+00:00")
    _ep("pull", package_path)
    _editor_saves(tmp_path, repo, coop, monkeypatch, "second", "2026-12-15T01:00:00+00:00")
    # The package learns of the second save, then the branch goes from the remote.
    survey = Survey.git.load(package_path, sync_coop=False)
    survey.git.fetch()
    branch = gitpkg.git(repo, "symbolic-ref", "--short", "HEAD", capture=True).strip()
    gitpkg.git(repo, "update-ref", "-d", f"refs/heads/{branch}")
    before = gitpkg.head_commit(_worktree(package_path))

    code, out = _ep("pull", package_path)

    assert code != 0
    assert "git pull --ff-only" in out["error"]["message"]
    assert gitpkg.head_commit(_worktree(package_path)) == before


def test_the_recovery_fast_forwards_under_the_same_checks_as_a_pull(
    tmp_path, coop, git_host, monkeypatch
):
    """With signatures required for a merge, an unsigned commit is not taken by
    a fast-forward, so the recovery must not take it either."""
    package_path, _, repo = _pushed_package(tmp_path, coop, git_host)
    _editor_saves(tmp_path, repo, coop, monkeypatch, "first", "2026-12-15T00:00:00+00:00")
    _ep("pull", package_path)
    _editor_saves(tmp_path, repo, coop, monkeypatch, "second", "2026-12-15T01:00:00+00:00")
    before = gitpkg.head_commit(_worktree(package_path))
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "merge.verifySignatures")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "true")

    code, out = _ep("pull", package_path)

    assert code != 0, out
    assert "signature" in out["error"]["message"].lower()
    worktree = _worktree(package_path)
    assert gitpkg.head_commit(worktree) == before
    assert Survey.git.load(package_path, sync_coop=False).name == "first"


def test_a_refused_recovery_leaves_a_live_object_as_it_was(
    tmp_path, coop, git_host, monkeypatch
):
    package_path, _, repo = _pushed_package(tmp_path, coop, git_host)
    _editor_saves(tmp_path, repo, coop, monkeypatch, "first", "2026-12-15T00:00:00+00:00")
    _ep("pull", package_path)
    _editor_saves(tmp_path, repo, coop, monkeypatch, "second", "2026-12-15T01:00:00+00:00")
    survey = Survey.git.load(package_path, sync_coop=False)
    before = survey.git.commit
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "merge.verifySignatures")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "true")

    with pytest.raises(Exception, match="(?i)signature"):
        survey.git.pull(remote=gitpkg.REMOTE_NAME)

    assert gitpkg.head_commit(survey.git.worktree_path) == before
    monkeypatch.delenv("GIT_CONFIG_COUNT")
    survey.git.fetch(remote=gitpkg.REMOTE_NAME)  # repacks the archive
    assert gitpkg.head_commit(_worktree(package_path)) == before
    assert Survey.git.load(package_path, sync_coop=False).name == "first"
