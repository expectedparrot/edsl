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
    _coop_has(monkeypatch, coop, survey, updated)


def _coop_has(monkeypatch, coop, survey, updated):
    """Coop holds ``survey`` with update time ``updated``; returns the list of
    downloads made from then on."""
    downloads = []

    def pull(cls, url_or_uuid, expected_parrot_url=None):
        downloads.append(url_or_uuid)
        return survey

    coop["last_updated_ts"] = updated
    monkeypatch.setattr(Survey, "pull", classmethod(pull))
    return downloads


def _worktree(package_path: Path) -> Path:
    return gitpkg.unpack_package_archive(package_path, package_suffix=".ep")


def _commit_count(package_path: Path) -> int:
    worktree = _worktree(package_path)
    return int(gitpkg.git(worktree, "rev-list", "--count", "HEAD", capture=True))


def _synced_ts(package_path: Path):
    return gitpkg.read_coop_synced_ts(_worktree(package_path))


def test_pull_keeps_working_after_each_editor_save(tmp_path, coop, git_host, monkeypatch):
    package_path, _, repo = _pushed_package(tmp_path, coop, git_host)

    for number, name in enumerate(["first", "second", "third"]):
        updated = f"2026-12-15T0{number}:00:00+00:00"
        _editor_saves(tmp_path, repo, coop, monkeypatch, name, updated)

        code, out = _ep("pull", package_path)

        assert code == 0, out
        assert out["data"]["operation"] == "updated"
        assert out["data"]["git"]["commit"] == _head(repo)
        assert Survey.git.load(package_path, sync_coop=False).name == name
        # No commit of the package's own: nothing the remote lacks.
        assert _head(_worktree(package_path)) == _head(repo)
        assert gitpkg.status_lines(_worktree(package_path)) == []
        assert _synced_ts(package_path) == updated


def test_pull_adds_no_commit_when_another_edsl_version_wrote_the_editors_commit(
    tmp_path, coop, git_host, monkeypatch
):
    """Rewriting the same object with this EDSL changes the manifest's
    ``edsl_version``; that alone is not a change to commit."""
    import edsl

    package_path, _, repo = _pushed_package(tmp_path, coop, git_host)
    with monkeypatch.context() as other_version:
        other_version.setattr(edsl, "__version__", "0.0.1")
        _editor_saves(
            tmp_path, repo, coop, monkeypatch, "renamed", "2026-12-15T00:00:00+00:00"
        )
    manifest = gitpkg.git(repo, "show", "HEAD:manifest.json", capture=True)
    assert json.loads(manifest)["edsl_version"] == "0.0.1"

    code, out = _ep("pull", package_path)

    assert code == 0, out
    assert _head(_worktree(package_path)) == _head(repo)
    assert gitpkg.status_lines(_worktree(package_path)) == []


def test_pull_copies_in_an_object_changed_on_coop_with_no_git_commit(
    tmp_path, coop, git_host, monkeypatch
):
    """An edit that writes no git history, as the old Builder's does."""
    package_path, _, repo = _pushed_package(tmp_path, coop, git_host)
    before = _commit_count(package_path)
    renamed = Survey.example()
    renamed.name = "renamed on coop"
    _coop_has(monkeypatch, coop, renamed, "2026-12-15T00:00:00+00:00")

    code, out = _ep("pull", package_path)

    assert code == 0, out
    assert out["data"]["operation"] == "updated"
    assert out["data"]["result"]["status"] == "ok"
    assert Survey.git.load(package_path, sync_coop=False).name == "renamed on coop"
    assert _commit_count(package_path) == before + 1
    assert _head(_worktree(package_path)) != _head(repo)
    # That commit carries the time in coop_info.json, as on main.
    coop_info = json.loads((_worktree(package_path) / "coop_info.json").read_text())
    assert coop_info["last_updated_ts"] == "2026-12-15T00:00:00+00:00"
    assert _synced_ts(package_path) is None


def test_a_package_without_the_setting_moves_over_on_its_first_pull(
    tmp_path, coop, git_host, monkeypatch
):
    """An old package has its sync time only in ``coop_info.json``. A pull when
    Coop's time has moved records the new time in the setting, without a commit
    when the object is the same; a pull when it has not moved downloads nothing."""
    package_path, _, repo = _pushed_package(tmp_path, coop, git_host)
    survey = Survey.git.load(package_path, sync_coop=False)
    info = survey.git._read_coop_info()
    survey.git._write_coop_info_and_commit(
        {**info, "last_updated_ts": "2026-12-14T00:00:00+00:00"}, message="old sync"
    )
    survey.git.push(remote=gitpkg.REMOTE_NAME)
    assert _synced_ts(package_path) is None
    before = _head(_worktree(package_path))
    downloads = _coop_has(monkeypatch, coop, survey, "2026-12-14T00:00:00+00:00")

    code, out = _ep("pull", package_path)

    assert code == 0, out
    assert downloads == [] and out["data"]["operation"] == "unchanged"
    assert _synced_ts(package_path) is None

    coop["last_updated_ts"] = "2026-12-15T00:00:00+00:00"
    code, out = _ep("pull", package_path)

    assert code == 0, out
    assert len(downloads) == 1
    assert out["data"]["operation"] == "unchanged"
    assert _head(_worktree(package_path)) == before == _head(repo)
    assert _synced_ts(package_path) == "2026-12-15T00:00:00+00:00"
    coop_info = json.loads((_worktree(package_path) / "coop_info.json").read_text())
    assert coop_info["last_updated_ts"] == "2026-12-14T00:00:00+00:00"

    code, out = _ep("pull", package_path)

    assert code == 0, out
    assert len(downloads) == 1 and out["data"]["operation"] == "unchanged"


def test_the_sync_time_survives_saving_and_reopening_the_package(
    tmp_path, coop, git_host, monkeypatch
):
    package_path, _, repo = _pushed_package(tmp_path, coop, git_host)
    updated = "2026-12-15T00:00:00+00:00"
    downloads = _coop_has(monkeypatch, coop, Survey.example(), updated)
    _ep("pull", package_path)
    assert len(downloads) == 1

    survey = Survey.git.load(package_path)
    survey.name = "edited locally"
    survey.git.save(message="local edit")
    reopened = Survey.git.load(package_path)

    assert reopened.name == "edited locally"
    assert len(downloads) == 1
    assert _synced_ts(package_path) == updated
    # The time is in the package's git config only, never in its history.
    history = gitpkg.git(_worktree(package_path), "log", "-p", "--all", capture=True)
    assert updated not in history


@pytest.mark.parametrize(
    "value, kept",
    [
        ("2026-12-15T00:00:00.123456+00:00", True),
        ("2026-12-15 00:00:00", True),
        ("1765756800", True),
        ("x\" \n[core]\n\tfsmonitor = touch /tmp/pwned", False),
        ("$(touch /tmp/pwned)", False),
        ("--unset-all", False),
        ("9" * 65, False),
    ],
)
def test_only_a_timestamp_survives_as_the_sync_time(tmp_path, value, kept):
    structure = gitpkg._read_safe_config_structure(
        f"[edsl]\n\tcoop-synced-ts = {value}\n\tother = 1\n"
    )
    config = gitpkg._build_safe_config(structure)

    assert ("coop-synced-ts" in config) is kept
    assert gitpkg._is_safe_timestamp(value) is kept
    assert "fsmonitor" not in config and "other" not in config and "pwned" not in config


def test_pull_adds_no_commit_for_an_agent_list_that_is_the_same_on_coop(
    tmp_path, coop, monkeypatch
):
    """The AgentList writer puts the package directory's name in README.md."""
    from edsl import Agent, AgentList

    package_path = tmp_path / "agents.agent_list.ep"
    agents = AgentList([Agent(name="ada", traits={"age": 36})])
    agents.git.save(package_path, message="agents")
    agents.git._write_coop_info_and_commit(
        {"uuid": str(uuid.uuid4()), "last_updated_ts": "2026-12-14T00:00:00+00:00"},
        message="coop info",
    )
    before = gitpkg.head_commit(_worktree(package_path))
    same = AgentList([Agent(name="ada", traits={"age": 36})])
    coop["last_updated_ts"] = "2026-12-15T00:00:00+00:00"
    monkeypatch.setattr(
        AgentList, "pull", classmethod(lambda cls, url_or_uuid, expected_parrot_url=None: same)
    )

    code, out = _ep("pull", package_path)

    assert code == 0, out
    assert out["data"]["operation"] == "unchanged"
    assert gitpkg.head_commit(_worktree(package_path)) == before
    assert _synced_ts(package_path) == "2026-12-15T00:00:00+00:00"


def test_the_sync_time_does_not_count_on_a_branch_it_was_not_recorded_on(
    tmp_path, coop, git_host, monkeypatch
):
    """A branch that lacks the synced commit still gets Coop's version before
    anything is saved or pushed from it."""
    package_path, _, repo = _pushed_package(tmp_path, coop, git_host)
    Survey.git.load(package_path, sync_coop=False).git.branch("old")
    _editor_saves(tmp_path, repo, coop, monkeypatch, "edited", "2026-12-15T00:00:00+00:00")
    code, out = _ep("pull", package_path)
    assert code == 0, out
    assert _synced_ts(package_path) == "2026-12-15T00:00:00+00:00"
    downloads = _coop_has(
        monkeypatch, coop, Survey.git.load(package_path, sync_coop=False),
        "2026-12-15T00:00:00+00:00",
    )
    mine = Survey.git.load(package_path)
    mine.name = "my local edit"
    mine.git.save(message="local edit on main")
    assert downloads == []

    Survey.git.load(package_path, sync_coop=False).git.switch("old")
    assert _synced_ts(package_path) is None
    on_old = Survey.git.load(package_path)

    assert len(downloads) == 1
    assert on_old.git.current_branch == "old"
    assert on_old.name == "edited"

    # Back on main, its own record still stands: the local edit is kept.
    Survey.git.load(package_path, sync_coop=False).git.switch("main")
    on_main = Survey.git.load(package_path)

    assert len(downloads) == 1
    assert on_main.git.current_branch == "main"
    assert on_main.name == "my local edit"


def test_saving_coops_version_from_memory_does_not_mark_the_old_commit_as_synced(
    tmp_path, coop, git_host, monkeypatch
):
    """Two branches at one commit, Coop moves on, and an in-memory copy of
    Coop's version is saved on one branch. The other branch is still behind
    Coop and must get Coop's version before anything is pushed from it."""
    package_path, _, repo = _pushed_package(tmp_path, coop, git_host)
    Survey.git.load(package_path, sync_coop=False).git.branch("other")
    on_coop = Survey.example()
    on_coop.name = "newer on coop"
    downloads = _coop_has(monkeypatch, coop, on_coop, "2026-12-15T00:00:00+00:00")
    in_memory = Survey.git.load(package_path, sync_coop=False)
    in_memory.name = "newer on coop"

    in_memory.git.save(message="save coop's version")

    assert _synced_ts(package_path) is None
    Survey.git.load(package_path, sync_coop=False).git.switch("other")
    on_other = Survey.git.load(package_path)

    assert len(downloads) == 2
    assert on_other.git.current_branch == "other"
    assert on_other.name == "newer on coop"


def test_pull_copies_in_a_coop_change_to_files_the_users_git_ignores(
    tmp_path, coop, git_host, monkeypatch
):
    package_path, _, repo = _pushed_package(tmp_path, coop, git_host)
    # A change to one question's options is written under questions/ only.
    changed = Survey.example().to_dict()
    changed["questions"][0]["question_options"] = ["yes", "no", "maybe"]
    _coop_has(monkeypatch, coop, Survey.from_dict(changed), "2026-12-15T00:00:00+00:00")
    (tmp_path / "ignore").write_text("questions/\n")
    (tmp_path / "gitconfig").write_text(f"[core]\n\texcludesFile = {tmp_path / 'ignore'}\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gitconfig"))

    code, out = _ep("pull", package_path)

    assert code == 0, out
    pulled = Survey.git.load(package_path, sync_coop=False)
    assert pulled.questions[0].question_options == ["yes", "no", "maybe"]


def test_pull_still_records_coops_uuid_in_a_package_bound_by_alias(
    tmp_path, coop, git_host, monkeypatch
):
    """Same content, but ``coop_info.json`` gains the uuid: committed, once.
    The download is by the uuid Coop returned for the alias, not by the alias."""
    import edsl.coop as coop_module

    package_path, object_uuid, repo = _pushed_package(tmp_path, coop, git_host)
    monkeypatch.setattr(
        coop_module.Coop,
        "get_metadata",
        lambda self, url_or_uuid: {
            "uuid": object_uuid, "last_updated_ts": coop["last_updated_ts"]
        },
    )
    survey = Survey.git.load(package_path, sync_coop=False)
    survey.git._write_coop_info_and_commit(
        {"alias_url": "https://example.com/content/tester/my-survey"},
        message="bound by alias",
    )
    survey.git.push(remote=gitpkg.REMOTE_NAME)
    before = _commit_count(package_path)
    downloads = _coop_has(monkeypatch, coop, survey, "2026-12-15T00:00:00+00:00")

    code, out = _ep("pull", package_path)

    assert code == 0, out
    assert downloads == [object_uuid]
    coop_info = json.loads((_worktree(package_path) / "coop_info.json").read_text())
    assert coop_info["uuid"] == object_uuid
    assert _commit_count(package_path) == before + 1

    code, out = _ep("pull", package_path)

    assert code == 0, out
    assert _commit_count(package_path) == before + 1


@pytest.mark.parametrize(
    "commit, kept", [("a" * 40, True), ("a" * 64, True), ("--unset-all", False), ("HEAD", False)]
)
def test_only_a_commit_id_survives_as_the_synced_commit(commit, kept):
    structure = gitpkg._read_safe_config_structure(
        f"[edsl]\n\tcoop-synced-commit = {commit}\n"
    )

    assert ("coop-synced-commit" in gitpkg._build_safe_config(structure)) is kept
