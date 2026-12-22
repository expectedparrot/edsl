"""ep push/clone/pull/log/delete with a package's obj-<uuid> git repo."""

import copy
import json
import shutil
import subprocess
import types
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
        "last_updated_ts": None, "metadata": {}, "patched": [],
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
            metadata.update(calls["metadata"])
            return metadata

        def get(self, url_or_uuid):
            return Survey.example()

        def patch(self, url_or_uuid, **kwargs):
            calls["patched"].append(kwargs.get("value"))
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


# --- A Coop sync that finds the same content adds no commit -----------------

SYNC_FILE = Path(".git") / "edsl" / "coop_sync.json"


def _unpacked(package_path: Path) -> Path:
    return gitpkg.unpack_package_archive(package_path, package_suffix=".ep")


def _package_head(package_path: Path) -> str:
    return gitpkg.head_commit(_unpacked(package_path))


def _sync_record(package_path: Path):
    """The private file's content, or None when the package has none."""
    sync_file = _unpacked(package_path) / SYNC_FILE
    return json.loads(sync_file.read_text()) if sync_file.exists() else None


def _coop_serves(monkeypatch, coop, cls, obj, time):
    """Coop now holds ``obj`` at ``time``; returns the identifiers downloaded."""
    downloads = []

    def pull(klass, url_or_uuid, expected_parrot_url=None):
        downloads.append(str(url_or_uuid))
        return obj

    coop["last_updated_ts"] = time
    monkeypatch.setattr(cls, "pull", classmethod(pull))
    return downloads


def _editor_saves(editor_path: Path, name: str) -> Survey:
    """What the collaborative editor does on save: one commit that changes the
    object, pushed to the object's repo. Returns the survey Coop then holds."""
    survey = Survey.git.load(editor_path, sync_coop=False)
    survey.name = name
    survey.git.save(message=f"editor: {name}", sync_coop=False)
    survey.git.push(remote=gitpkg.REMOTE_NAME)
    return survey


def _package_and_editor(tmp_path, coop, git_host):
    package_path, object_uuid, repo = _pushed_package(tmp_path, coop, git_host)
    editor_path = tmp_path / "editor.ep"
    code, out = _ep("clone", f"file://{repo}", "--path", editor_path)
    assert code == 0, out
    return package_path, editor_path, repo


def _three_editor_saves_each_pulled(tmp_path, coop, git_host, monkeypatch, save):
    package_path, editor_path, repo = _package_and_editor(tmp_path, coop, git_host)
    downloads = []
    for n in (1, 2, 3):
        edited = save(editor_path, f"edit {n}")
        downloads = _coop_serves(
            monkeypatch, coop, Survey, edited, f"2026-12-0{n}T10:00:00+00:00"
        )

        code, out = _ep("pull", package_path)

        assert code == 0, out
        assert out["data"]["operation"] == "updated"
        # No commit the remote lacks: the package is exactly at the repo's head.
        assert _package_head(package_path) == _head(repo)
        assert len(downloads) == 1
        assert Survey.git.load(package_path, sync_coop=False).name == f"edit {n}"

    code, out = _ep("pull", package_path)

    assert code == 0, out
    assert out["data"]["operation"] == "unchanged"
    assert len(downloads) == 1  # the fourth pull downloads nothing
    assert _package_head(package_path) == _head(repo)


def test_pulls_after_editor_saves_add_no_commit_and_keep_fast_forwarding(
    tmp_path, coop, git_host, monkeypatch
):
    _three_editor_saves_each_pulled(
        tmp_path, coop, git_host, monkeypatch, _editor_saves
    )


def test_pulls_after_saves_by_another_edsl_version_add_no_commit(
    tmp_path, coop, git_host, monkeypatch
):
    import edsl

    def save_with_another_edsl(editor_path, name):
        with monkeypatch.context() as patch:
            patch.setattr(edsl, "__version__", "0.0.1.editor")
            edited = _editor_saves(editor_path, name)
        manifest = gitpkg.read_manifest_file(_unpacked(editor_path))
        assert manifest["edsl_version"] == "0.0.1.editor"
        return edited

    _three_editor_saves_each_pulled(
        tmp_path, coop, git_host, monkeypatch, save_with_another_edsl
    )


def test_pull_copies_in_and_commits_a_coop_change_with_no_git_commit(
    tmp_path, coop, git_host, monkeypatch
):
    package_path, _, repo = _pushed_package(tmp_path, coop, git_host)
    builder_edit = Survey.example()
    builder_edit.name = "edited in the old Builder"
    time = "2026-12-05T10:00:00+00:00"
    _coop_serves(monkeypatch, coop, Survey, builder_edit, time)

    code, out = _ep("pull", package_path)

    assert code == 0, out
    assert out["data"]["operation"] == "updated"
    worktree = _unpacked(package_path)
    assert gitpkg.git(worktree, "rev-parse", "HEAD~1", capture=True).strip() == _head(repo)
    assert gitpkg.status_lines(worktree) == []
    assert json.loads((worktree / "coop_info.json").read_text())["last_updated_ts"] == time
    assert Survey.git.load(package_path, sync_coop=False).name == builder_edit.name
    assert not (worktree / SYNC_FILE).exists()


def test_a_package_with_no_sync_file_uses_coop_info_then_gets_the_file(
    tmp_path, coop, monkeypatch
):
    first = "2026-12-05T10:00:00+00:00"
    package_path = tmp_path / "survey.ep"
    survey = Survey.example()
    survey.git.save(package_path)
    survey.git._write_coop_info_and_commit(
        {"uuid": str(uuid.uuid4()), "owner_username": "tester", "last_updated_ts": first},
        message="link",
    )
    head = _package_head(package_path)
    downloads = _coop_serves(monkeypatch, coop, Survey, Survey.example(), first)

    code, out = _ep("pull", package_path)

    assert code == 0, out
    assert downloads == [] and _sync_record(package_path) is None

    second = "2026-12-06T10:00:00+00:00"
    downloads = _coop_serves(monkeypatch, coop, Survey, Survey.example(), second)

    code, out = _ep("pull", package_path)

    assert code == 0, out
    # The commit did not move, so the pull reports no update.
    assert out["data"]["operation"] == "unchanged"
    assert out["data"]["result"]["status"] == "unchanged"
    assert len(downloads) == 1
    assert _package_head(package_path) == head
    assert _sync_record(package_path) == {"last_updated_ts": second}
    info = json.loads((_unpacked(package_path) / "coop_info.json").read_text())
    assert info["last_updated_ts"] == first


def test_the_sync_file_survives_save_copy_and_reopen_untracked_and_clean(
    tmp_path, coop, git_host, monkeypatch
):
    package_path, _, _ = _pushed_package(tmp_path, coop, git_host)
    time = "2026-12-05T10:00:00+00:00"
    downloads = _coop_serves(monkeypatch, coop, Survey, Survey.example(), time)
    _ep("pull", package_path)
    assert _sync_record(package_path) == {"last_updated_ts": time}

    survey = Survey.git.load(package_path)
    survey.name = "a local edit"
    survey.git.save(message="local edit")  # ensure_clean runs here
    copy_path = tmp_path / "copy.ep"
    shutil.copy(package_path, copy_path)
    reopened = Survey.git.load(copy_path)

    assert len(downloads) == 1  # load, save and reopen all skipped the download
    assert _sync_record(copy_path) == {"last_updated_ts": time}
    worktree = reopened.git.worktree_path
    gitpkg.ensure_clean(worktree, "save")
    assert gitpkg.status_lines(worktree) == []
    tracked = gitpkg.git(worktree, "ls-files", capture=True)
    assert "coop_sync" not in tracked


def test_save_compares_what_is_committed_and_keeps_unsaved_edits(
    tmp_path, coop, git_host, monkeypatch
):
    package_path, _, _ = _pushed_package(tmp_path, coop, git_host)
    head = _package_head(package_path)
    survey = Survey.git.load(package_path)
    survey.name = "not saved yet"
    time = "2026-12-05T10:00:00+00:00"
    _coop_serves(monkeypatch, coop, Survey, Survey.example(), time)

    info = survey.git.save(message="my edit")

    # Coop equals the commit, not the edited object in memory: no sync commit,
    # and the edit is kept and saved.
    assert survey.name == "not saved yet"
    worktree = _unpacked(package_path)
    assert gitpkg.git(worktree, "rev-parse", "HEAD~1", capture=True).strip() == head
    assert info["commit"] == gitpkg.head_commit(worktree)
    assert Survey.git.load(package_path, sync_coop=False).name == "not saved yet"
    assert _sync_record(package_path) == {"last_updated_ts": time}


def test_a_stale_copy_sharing_the_checkout_is_refreshed_before_a_push(
    tmp_path, coop, git_host, monkeypatch
):
    package_path, editor_path, _ = _package_and_editor(tmp_path, coop, git_host)
    stale = Survey.git.load(package_path)
    other = copy.deepcopy(stale)  # shares the checkout
    edited = _editor_saves(editor_path, "the collaborator's edit")
    _coop_serves(monkeypatch, coop, Survey, edited, "2026-12-05T10:00:00+00:00")
    other.git.pull(remote=gitpkg.REMOTE_NAME)  # moves the checkout, not ``stale``

    stale.git.coop_push()

    # ``stale`` missed the pull, so it is refreshed from Coop as on main and
    # the collaborator's edit is what goes back to Coop.
    assert coop["patched"][-1].name == "the collaborator's edit"
    assert Survey.git.load(package_path, sync_coop=False).name == "the collaborator's edit"


def _linked_package(tmp_path, obj, name):
    """A saved package of any type with a committed coop_info.json."""
    package_path = tmp_path / name
    obj.git.save(package_path)
    obj.git._write_coop_info_and_commit(
        {"uuid": str(uuid.uuid4()), "owner_username": "tester"}, message="link"
    )
    return package_path


def test_a_type_that_writes_its_directory_name_still_compares_equal(
    tmp_path, coop, monkeypatch
):
    from edsl import AgentList

    package_path = _linked_package(tmp_path, AgentList.example(), "people.ep")
    head = _package_head(package_path)
    time = "2026-12-05T10:00:00+00:00"
    _coop_serves(monkeypatch, coop, AgentList, AgentList.example(), time)

    AgentList.git.load(package_path)

    assert _package_head(package_path) == head
    assert _sync_record(package_path) == {"last_updated_ts": time}


def test_a_global_gitignore_cannot_hide_a_real_difference(
    tmp_path, coop, git_host, monkeypatch
):
    package_path, _, _ = _pushed_package(tmp_path, coop, git_host)
    head = _package_head(package_path)
    changed = Survey.example()
    changed.questions[0].question_text = "A different question?"
    assert changed != Survey.example()
    _coop_serves(monkeypatch, coop, Survey, changed, "2026-12-05T10:00:00+00:00")
    (tmp_path / "ignore").write_text("questions/\n")
    (tmp_path / "gitconfig").write_text(
        f"[core]\n\texcludesFile = {tmp_path / 'ignore'}\n"
    )
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gitconfig"))

    code, out = _ep("pull", package_path)

    assert code == 0, out
    assert _sync_record(package_path) is None
    assert _package_head(package_path) != head


def test_results_keep_the_committing_sync(tmp_path, coop, monkeypatch):
    from edsl import Results

    # Equal files do not prove equal objects: Results are written without
    # their cache.
    package_path = _linked_package(tmp_path, Results.example(), "results.ep")
    head = _package_head(package_path)
    time = "2026-12-05T10:00:00+00:00"
    same = Results.git.load(package_path, sync_coop=False)
    _coop_serves(monkeypatch, coop, Results, same, time)

    Results.git.load(package_path)

    worktree = _unpacked(package_path)
    assert gitpkg.git(worktree, "rev-parse", "HEAD~1", capture=True).strip() == head
    assert json.loads((worktree / "coop_info.json").read_text())["last_updated_ts"] == time
    assert not (worktree / SYNC_FILE).exists()


@pytest.mark.parametrize(
    "key",
    ["alias", "alias_url", "url", "owner_username", "object_type", "description", "visibility"],
)
def test_metadata_a_person_sets_is_committed_with_the_same_content(
    tmp_path, coop, git_host, monkeypatch, key
):
    package_path, _, _ = _pushed_package(tmp_path, coop, git_host)
    head = _package_head(package_path)
    coop["metadata"] = {key: "set by a person"}
    _coop_serves(monkeypatch, coop, Survey, Survey.example(), "2026-12-05T10:00:00+00:00")

    code, out = _ep("pull", package_path)

    assert code == 0, out
    assert out["data"]["operation"] == "updated"
    worktree = _unpacked(package_path)
    assert gitpkg.git(worktree, "rev-parse", "HEAD~1", capture=True).strip() == head
    assert json.loads((worktree / "coop_info.json").read_text())[key] == "set by a person"
    assert not (worktree / SYNC_FILE).exists()


def test_metadata_coop_moves_on_its_own_is_not_committed(
    tmp_path, coop, git_host, monkeypatch
):
    package_path, _, _ = _pushed_package(tmp_path, coop, git_host)
    head = _package_head(package_path)
    coop["metadata"] = {
        "version": "9.9.9", "created_ts": "2026-01-01T00:00:00+00:00", "views": 12,
    }
    time = "2026-12-05T10:00:00+00:00"
    _coop_serves(monkeypatch, coop, Survey, Survey.example(), time)

    code, out = _ep("pull", package_path)

    assert code == 0, out
    assert _package_head(package_path) == head
    assert _sync_record(package_path) == {"last_updated_ts": time}


def test_an_alias_bound_package_downloads_by_the_uuid_coop_returned(
    tmp_path, coop, monkeypatch
):
    package_path = tmp_path / "survey.ep"
    survey = Survey.example()
    survey.git.save(package_path)
    survey.git._write_coop_info_and_commit(
        {"alias_url": "https://www.expectedparrot.com/content/tester/my-survey"},
        message="link by alias",
    )
    head = _package_head(package_path)
    downloads = _coop_serves(
        monkeypatch, coop, Survey, Survey.example(), "2026-12-05T10:00:00+00:00"
    )
    object_uuid = str(uuid.uuid4())
    coop["metadata"] = {"uuid": object_uuid}

    Survey.git.load(package_path)

    assert downloads == [object_uuid]
    # The uuid is new to coop_info.json, so it is committed as on main.
    worktree = _unpacked(package_path)
    assert gitpkg.git(worktree, "rev-parse", "HEAD~1", capture=True).strip() == head
    assert json.loads((worktree / "coop_info.json").read_text())["uuid"] == object_uuid


def test_the_time_is_stored_and_compared_exactly_as_coop_returned_it(
    tmp_path, coop, git_host, monkeypatch
):
    package_path, _, _ = _pushed_package(tmp_path, coop, git_host)
    time = " 2026-12-05T10:00:00+00:00 \n"
    downloads = _coop_serves(monkeypatch, coop, Survey, Survey.example(), time)

    _ep("pull", package_path)
    _ep("pull", package_path)

    assert _sync_record(package_path) == {"last_updated_ts": time}
    assert len(downloads) == 1

    coop["last_updated_ts"] = time.strip()  # a different string is a different time
    _ep("pull", package_path)

    assert len(downloads) == 2
    assert _sync_record(package_path) == {"last_updated_ts": time.strip()}


def _repack_with(package_path: Path, change) -> None:
    worktree = _unpacked(package_path)
    change(worktree)
    gitpkg.pack_package_archive(worktree, package_path, package_suffix=".ep")


@pytest.mark.parametrize(
    "content",
    ['{"last_updated_ts": ["T"]}', '{"last_updated_ts": 5}', '["T"]', '"T"', "not json"],
)
def test_a_sync_file_that_is_not_a_json_string_record_is_ignored(
    tmp_path, coop, git_host, monkeypatch, content
):
    package_path, _, _ = _pushed_package(tmp_path, coop, git_host)

    def plant(worktree):
        (worktree / SYNC_FILE).parent.mkdir(parents=True)
        (worktree / SYNC_FILE).write_text(content)

    _repack_with(package_path, plant)
    downloads = _coop_serves(monkeypatch, coop, Survey, Survey.example(), "T")

    code, out = _ep("pull", package_path)

    assert code == 0, out
    assert len(downloads) == 1
    assert _sync_record(package_path) == {"last_updated_ts": "T"}


def test_a_sync_time_that_cannot_be_recorded_falls_back_to_a_commit(
    tmp_path, coop, git_host, monkeypatch
):
    package_path, _, _ = _pushed_package(tmp_path, coop, git_host)
    head = _package_head(package_path)
    # A file where the folder should be: the record cannot be written.
    _repack_with(package_path, lambda worktree: (worktree / ".git" / "edsl").write_text(""))
    time = "2026-12-05T10:00:00+00:00"
    _coop_serves(monkeypatch, coop, Survey, Survey.example(), time)

    code, out = _ep("pull", package_path)

    assert code == 0, out
    worktree = _unpacked(package_path)
    assert gitpkg.git(worktree, "rev-parse", "HEAD~1", capture=True).strip() == head
    assert json.loads((worktree / "coop_info.json").read_text())["last_updated_ts"] == time


def test_a_failed_comparison_falls_back_to_a_commit(
    tmp_path, coop, git_host, monkeypatch
):
    from edsl.base import git_accessor

    package_path, _, _ = _pushed_package(tmp_path, coop, git_host)
    head = _package_head(package_path)
    _coop_serves(monkeypatch, coop, Survey, Survey.example(), "2026-12-05T10:00:00+00:00")

    def no_scratch(*args, **kwargs):
        raise OSError("no scratch space")

    # Replace the module's own name only, not the shared tempfile module.
    monkeypatch.setattr(
        git_accessor,
        "tempfile",
        types.SimpleNamespace(TemporaryDirectory=no_scratch),
        raising=False,
    )

    code, out = _ep("pull", package_path)

    assert code == 0, out
    assert _package_head(package_path) != head
    assert _sync_record(package_path) is None
