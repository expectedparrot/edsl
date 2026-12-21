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
            metadata.update(calls.get("metadata", {}))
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


def _worktree(package_path: Path) -> Path:
    return gitpkg.unpack_package_archive(package_path, package_suffix=".ep")


def _coop_download_fails(monkeypatch):
    def fail(cls, url_or_uuid, expected_parrot_url=None):
        raise AssertionError("the object was downloaded from Coop")

    monkeypatch.setattr(Survey, "pull", classmethod(fail))


def test_pull_adds_no_commit_of_its_own_after_each_editor_save(
    tmp_path, coop, git_host, monkeypatch
):
    package_path, _, repo = _pushed_package(tmp_path, coop, git_host)

    for number, name in enumerate(["first", "second", "third"]):
        updated = f"2026-12-15T0{number}:00:00+00:00"
        _editor_saves(tmp_path, repo, coop, monkeypatch, name, updated)

        code, out = _ep("pull", package_path)

        assert code == 0, out
        assert out["data"]["operation"] == "updated"
        assert out["data"]["git"]["commit"] == _head(repo)
        assert Survey.git.load(package_path, sync_coop=False).name == name
        # No commit that the remote lacks, so the next pull fast-forwards.
        worktree = _worktree(package_path)
        assert gitpkg.head_commit(worktree) == _head(repo)
        assert gitpkg.coop_synced_ts(worktree) == updated

    # The times now match: nothing to download, nothing to report.
    _coop_download_fails(monkeypatch)
    code, out = _ep("pull", package_path)
    assert code == 0, out
    assert out["data"]["operation"] == "unchanged"


def test_pull_still_copies_in_an_object_changed_on_coop_only(
    tmp_path, coop, git_host, monkeypatch
):
    """An edit that writes no git history (the old Builder)."""
    package_path, _, repo = _pushed_package(tmp_path, coop, git_host)
    edited = Survey.example()
    edited.name = "edited on coop"
    _coop_has_a_newer_version(monkeypatch, coop, edited)

    code, out = _ep("pull", package_path)

    assert code == 0, out
    assert out["data"]["operation"] == "updated"
    assert out["data"]["result"]["status"] == "ok"
    assert Survey.git.load(package_path, sync_coop=False).name == "edited on coop"
    worktree = _worktree(package_path)
    # One commit on top of the remote's history, holding the edit.
    assert gitpkg.git(worktree, "rev-parse", "HEAD~1", capture=True).strip() == _head(repo)
    committed = json.loads(gitpkg.git(worktree, "show", "HEAD:coop_info.json", capture=True))
    assert committed["last_updated_ts"] == coop["last_updated_ts"]


def test_an_older_package_moves_to_the_private_setting_on_its_first_pull(
    tmp_path, coop, git_host, monkeypatch
):
    """Before the setting, the time was only in the committed coop_info.json."""
    coop["last_updated_ts"] = "2026-12-01T00:00:00+00:00"
    package_path, _, repo = _pushed_package(tmp_path, coop, git_host)
    worktree = _worktree(package_path)
    assert gitpkg.coop_synced_ts(worktree) is None
    assert json.loads((worktree / "coop_info.json").read_text())["last_updated_ts"] == (
        "2026-12-01T00:00:00+00:00"
    )

    # coop_info.json's time matches Coop's: no download, as before.
    _coop_download_fails(monkeypatch)
    code, out = _ep("pull", package_path)
    assert code == 0, out
    assert out["data"]["operation"] == "unchanged"

    _editor_saves(tmp_path, repo, coop, monkeypatch, "first", "2026-12-15T00:00:00+00:00")
    code, out = _ep("pull", package_path)

    assert code == 0, out
    worktree = _worktree(package_path)
    assert gitpkg.coop_synced_ts(worktree) == "2026-12-15T00:00:00+00:00"
    assert gitpkg.head_commit(worktree) == _head(repo)
    assert gitpkg.status_lines(worktree) == []
    # The committed file keeps the old time; the setting is what pull goes by.
    assert json.loads((worktree / "coop_info.json").read_text())["last_updated_ts"] == (
        "2026-12-01T00:00:00+00:00"
    )
    _coop_download_fails(monkeypatch)
    code, out = _ep("pull", package_path)
    assert code == 0, out
    assert out["data"]["operation"] == "unchanged"


def test_the_sync_time_survives_saving_and_reopening_the_package(
    tmp_path, coop, git_host, monkeypatch
):
    package_path, _, repo = _pushed_package(tmp_path, coop, git_host)
    _editor_saves(tmp_path, repo, coop, monkeypatch, "first", "2026-12-15T00:00:00+00:00")
    _ep("pull", package_path)
    _coop_download_fails(monkeypatch)

    survey = Survey.git.load(package_path)
    survey.name = "mine"
    survey.git.save(message="my own change")
    moved = tmp_path / "moved.ep"
    shutil.copy(package_path, moved)

    assert gitpkg.coop_synced_ts(_worktree(moved)) == "2026-12-15T00:00:00+00:00"
    assert Survey.git.load(moved).name == "mine"
    # Never committed, so never pushed or pulled.
    worktree = _worktree(moved)
    assert "2026-12-15" not in gitpkg.git(worktree, "show", "HEAD:coop_info.json", capture=True)
    assert gitpkg.status_lines(worktree) == []


@pytest.mark.parametrize("value", ["$(touch x)", "a/b", "x" * 65, "!sh"])
def test_unpacking_drops_a_sync_time_that_is_not_a_plain_timestamp(tmp_path, value):
    package_path = _saved_package(tmp_path)
    worktree = _worktree(package_path)
    with (worktree / ".git/config").open("a") as config:
        config.write(f"[edsl]\n\tcoop-last-updated-ts = {value}\n\thelper = !sh\n")
    assert not gitpkg.record_coop_synced_ts(worktree, value)
    gitpkg.pack_package_archive(worktree, package_path, package_suffix=".ep")

    config = (_worktree(package_path) / ".git/config").read_text()

    assert "edsl" not in config and "helper" not in config


def test_a_sync_time_recorded_on_one_branch_does_not_count_on_another(
    tmp_path, coop, git_host, monkeypatch
):
    """A branch cut before an editor save must still get Coop's copy before it
    is pushed, though the save was already pulled on main."""
    package_path, _, repo = _pushed_package(tmp_path, coop, git_host)
    survey = Survey.git.load(package_path, sync_coop=False)
    gitpkg.git(survey.git.worktree_path, "branch", "old")
    survey.git._pack_archive()
    _editor_saves(tmp_path, repo, coop, monkeypatch, "first", "2026-12-15T00:00:00+00:00")
    code, out = _ep("pull", package_path)
    assert code == 0, out
    survey = Survey.git.load(package_path, sync_coop=False)
    survey.git.switch("old")
    assert Survey.git.load(package_path, sync_coop=False).name != "first"
    sent = []
    import edsl.coop as coop_module

    monkeypatch.setattr(
        coop_module.Coop,
        "patch",
        lambda self, url_or_uuid, **kwargs: sent.append(kwargs["value"].name)
        or {"uuid": str(url_or_uuid)},
    )

    _ep("push", package_path)

    assert sent == ["first"]
    assert gitpkg.current_branch(_worktree(package_path)) == "old"

    # Back on main, what was recorded there still holds: an edit is saved
    # without Coop's unchanged copy being downloaded over it.
    Survey.git.load(package_path, sync_coop=False).git.switch("main")
    _coop_download_fails(monkeypatch)
    survey = Survey.git.load(package_path)
    survey.name = "mine"
    survey.git.save(message="my own change")
    assert Survey.git.load(package_path, sync_coop=False).name == "mine"


def test_pull_commits_a_change_of_visibility_but_not_of_time_and_version(
    tmp_path, coop, git_host, monkeypatch
):
    coop["last_updated_ts"] = "2026-12-01T00:00:00+00:00"
    coop["metadata"] = {"visibility": "private", "version": 1}
    package_path, _, repo = _pushed_package(tmp_path, coop, git_host)

    # An editor save: content arrives by git; only time and version move.
    coop["metadata"] = {"visibility": "private", "version": 2}
    _editor_saves(tmp_path, repo, coop, monkeypatch, "first", "2026-12-15T00:00:00+00:00")
    code, out = _ep("pull", package_path)
    assert code == 0, out
    assert gitpkg.head_commit(_worktree(package_path)) == _head(repo)

    # The owner makes it public: same content, and coop_info.json follows.
    coop["metadata"] = {"visibility": "public", "version": 3}
    coop["last_updated_ts"] = "2026-12-16T00:00:00+00:00"
    code, out = _ep("pull", package_path)

    assert code == 0, out
    assert out["data"]["operation"] == "updated"
    assert out["data"]["coop_info"]["visibility"] == "public"
    worktree = _worktree(package_path)
    assert gitpkg.git(worktree, "rev-parse", "HEAD~1", capture=True).strip() == _head(repo)
    committed = json.loads(gitpkg.git(worktree, "show", "HEAD:coop_info.json", capture=True))
    assert committed["visibility"] == "public"
    assert committed["last_updated_ts"] == "2026-12-16T00:00:00+00:00"
    _coop_download_fails(monkeypatch)
    code, out = _ep("pull", package_path)
    assert code == 0 and out["data"]["operation"] == "unchanged", out


def test_a_time_that_cannot_be_kept_privately_is_committed_as_before(
    tmp_path, coop, git_host, monkeypatch
):
    package_path, _, repo = _pushed_package(tmp_path, coop, git_host)
    unusual = "2026/12/15 00:00"
    assert not gitpkg.record_coop_synced_ts(_worktree(package_path), unusual)
    _editor_saves(tmp_path, repo, coop, monkeypatch, "first", unusual)

    code, out = _ep("pull", package_path)

    assert code == 0, out
    worktree = _worktree(package_path)
    committed = json.loads(gitpkg.git(worktree, "show", "HEAD:coop_info.json", capture=True))
    assert committed["last_updated_ts"] == unusual
    # So the next save does not download the same object over an edit.
    _coop_download_fails(monkeypatch)
    survey = Survey.git.load(package_path)
    survey.name = "mine"
    survey.git.save(message="my own change")
    assert Survey.git.load(package_path, sync_coop=False).name == "mine"


def test_a_package_bound_by_alias_downloads_by_the_uuid_coop_returns(
    tmp_path, coop, git_host, monkeypatch
):
    package_path, object_uuid, _ = _pushed_package(tmp_path, coop, git_host)
    survey = Survey.git.load(package_path, sync_coop=False)
    survey.git._write_coop_info({"alias_url": "https://example.invalid/tester/my-survey"})
    survey.git._commit_package_changes("bound by alias only")
    coop["metadata"] = {"uuid": object_uuid}
    coop["last_updated_ts"] = "2026-12-15T00:00:00+00:00"
    downloaded = []

    def pull(cls, url_or_uuid, expected_parrot_url=None):
        downloaded.append(url_or_uuid)
        return Survey.example()

    monkeypatch.setattr(Survey, "pull", classmethod(pull))

    code, out = _ep("pull", package_path)

    assert code == 0, out
    assert downloaded == [object_uuid]
