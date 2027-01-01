"""ep push/clone/pull/log/delete with a package's obj-<uuid> git repo."""

import copy
import hashlib
import json
import shutil
import subprocess
import tempfile
import types
import uuid
from pathlib import Path

import pytest
from click.testing import CliRunner

import edsl.__main__ as cli_module
from edsl import Survey
from edsl.base import git_package as gitpkg
from edsl.surveys.survey_git import _read_survey_dict_at_ref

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


def _catch_up(repo: Path, survey: Survey) -> dict:
    """What the catch-up route does: from its own fresh clone, put Coop's survey
    on top of the repo unless it is there already."""
    if not gitpkg.has_commits(repo):
        return {"status": "no_commits", "head_sha": None}
    with tempfile.TemporaryDirectory() as folder:
        clone = Survey.git.clone(f"file://{repo}", Path(folder) / "clone.ep")
        # As edsl reads them, not file by file; but reading can lose a part of a
        # pydantic schema, so those are taken from the file itself.
        in_git, on_coop = (s.to_dict(add_edsl_version=False) for s in (clone, survey))
        in_file = _read_survey_dict_at_ref(clone.git.worktree_path, "HEAD")
        for question, stored in zip(in_git["questions"], in_file["questions"]):
            if "pydantic_model_schema" in stored:
                question["pydantic_model_schema"] = stored["pydantic_model_schema"]
        for question in in_git["questions"] + on_coop["questions"]:
            question.get("pydantic_model_schema", {}).get("required", []).sort()
        if json.dumps(in_git, sort_keys=True) == json.dumps(on_coop, sort_keys=True):
            return {"status": "in_sync", "head_sha": clone.git.commit}
        clone.git._spec.refresh(clone, survey)
        clone.git.save(message="Coop's version", sync_coop=False)
        clone.git.push(remote=gitpkg.REMOTE_NAME)
        return {"status": "committed", "head_sha": clone.git.commit}


@pytest.fixture
def coop(monkeypatch, git_host):
    """Coop as the CLI sees it. It picks a new uuid per object, whose repo
    exists unless ``make_repo`` is off; its metadata reports ``last_updated_ts``
    once set; ``calls`` records what it was asked."""
    calls = {
        "push": [], "requests": [], "deleted": [], "make_repo": True,
        "last_updated_ts": None, "metadata": {}, "patched": [], "caught_up": [],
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
                return FakeResponse(
                    body={"objects": repos, "server_url": f"file://{git_host}"}
                )
            if uri.endswith("/catch-up"):
                object_uuid = uri.split("/")[-2]
                calls["caught_up"].append(object_uuid)
                return FakeResponse(
                    body=_catch_up(_repo(git_host, object_uuid), Survey.pull(object_uuid))
                )
            return FakeResponse(body={"deleted": True})

        def _resolve_server_response(self, response):
            pass

        def _validate_alias(self, alias):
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


def _without_a_git_repo(package_path: Path) -> None:
    """Drop origin. Without a shared git repo, Coop's newer version is still
    committed locally; with one, see test_cli_package_catch_up.py."""
    survey = Survey.git.load(package_path, sync_coop=False)
    survey.git.remote_remove(gitpkg.REMOTE_NAME)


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
    """The private file's content without its coop_info.json hash, or None when
    the package has none. The hash must be that of the checkout's file."""
    worktree = _unpacked(package_path)
    if not (worktree / SYNC_FILE).exists():
        return None
    record = json.loads((worktree / SYNC_FILE).read_text())
    assert record.pop("coop_info_sha256") == _coop_info_sha256(worktree)
    return record


def _coop_info_sha256(worktree: Path) -> str:
    return hashlib.sha256((worktree / "coop_info.json").read_bytes()).hexdigest()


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
    _without_a_git_repo(package_path)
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
    package_path = _linked_package(
        tmp_path, Survey.example(), "survey.ep", last_updated_ts=first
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


def test_save_decides_on_what_is_committed_and_takes_coops_object_as_main(
    tmp_path, coop, git_host, monkeypatch
):
    package_path, _, _ = _pushed_package(tmp_path, coop, git_host)
    _without_a_git_repo(package_path)
    head = _package_head(package_path)
    survey = Survey.git.load(package_path)
    survey.name = "not saved yet"
    time = "2026-12-05T10:00:00+00:00"
    _coop_serves(monkeypatch, coop, Survey, Survey.example(), time)

    survey.git.save(message="my edit")

    # Coop equals the commit (not the edited object in memory), so there is no
    # sync commit. As on main, the object in memory becomes Coop's.
    assert survey.name is None
    assert _package_head(package_path) == head
    assert _sync_record(package_path) == {"last_updated_ts": time}


@pytest.mark.parametrize("before_push", ["nothing", "a comment", "a git push"])
def test_a_stale_copy_sharing_the_checkout_is_refreshed_before_a_push(
    tmp_path, coop, git_host, monkeypatch, before_push
):
    package_path, editor_path, _ = _package_and_editor(tmp_path, coop, git_host)
    stale = Survey.git.load(package_path)
    other = copy.deepcopy(stale)  # shares the checkout
    edited = _editor_saves(editor_path, "the collaborator's edit")
    _coop_serves(monkeypatch, coop, Survey, edited, "2026-12-05T10:00:00+00:00")
    other.git.pull(remote=gitpkg.REMOTE_NAME)  # moves the checkout, not ``stale``
    if before_push == "a comment":
        stale.git.comments.add(body="Reviewed")
    elif before_push == "a git push":
        stale.git.push(remote=gitpkg.REMOTE_NAME)

    stale.git.coop_push()

    # ``stale`` is refreshed from Coop as on main, so the collaborator's edit
    # is what goes back to Coop.
    assert coop["patched"][-1].name == "the collaborator's edit"
    assert Survey.git.load(package_path, sync_coop=False).name == "the collaborator's edit"


def _linked_package(tmp_path, obj, name, record_uuid=True, **coop_info):
    """A saved package of any type with a committed coop_info.json."""
    package_path = tmp_path / name
    obj.git.save(package_path)
    obj.git._write_coop_info(
        {"uuid": str(uuid.uuid4()), "owner_username": "tester", **coop_info}
    )
    if record_uuid:
        gitpkg.record_object_uuid(obj.git.worktree_path)
    obj.git._commit_package_changes("link")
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
    _without_a_git_repo(package_path)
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
    _without_a_git_repo(package_path)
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
    [
        '{"last_updated_ts": ["T"]}', '{"last_updated_ts": 5}', '["T"]', '"T"', "not json",
        # No hash of coop_info.json, or one that is not a string or not its hash.
        '{"last_updated_ts": "T"}',
        '{"last_updated_ts": "T", "coop_info_sha256": 5}',
        '{"last_updated_ts": "T", "coop_info_sha256": "not the hash"}',
    ],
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
    _without_a_git_repo(package_path)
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
    _without_a_git_repo(package_path)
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


# --- "Same" is what git would stage if Coop's object were written over HEAD --


def _commit_into(package_path: Path, change) -> None:
    """Commit a change to the package's files, as some earlier save did."""
    worktree = _unpacked(package_path)
    change(worktree)
    gitpkg.git(worktree, "add", "-A", "-f", "--", ".")
    if gitpkg.has_staged_changes(worktree):
        gitpkg.git(
            worktree, "-c", "user.name=T", "-c", "user.email=t@example.invalid",
            "commit", "-m", "an earlier save",
        )
    gitpkg.pack_package_archive(worktree, package_path, package_suffix=".ep")


def _load_makes_no_commit(monkeypatch, coop, package_path, coop_object):
    head = _package_head(package_path)
    time = "2026-12-07T10:00:00+00:00"
    _coop_serves(monkeypatch, coop, Survey, coop_object, time)

    Survey.git.load(package_path)

    assert _package_head(package_path) == head
    assert _sync_record(package_path) == {"last_updated_ts": time}


def _load_commits(monkeypatch, coop, package_path, coop_object):
    head = _package_head(package_path)
    _coop_serves(monkeypatch, coop, Survey, coop_object, "2026-12-07T10:00:00+00:00")

    loaded = Survey.git.load(package_path)

    worktree = _unpacked(package_path)
    assert gitpkg.git(worktree, "rev-parse", "HEAD~1", capture=True).strip() == head
    assert not (worktree / SYNC_FILE).exists()
    return loaded


def _pydantic_survey(model) -> Survey:
    from edsl.questions import QuestionPydantic

    return Survey(
        [QuestionPydantic(question_name="p", question_text="Who?", pydantic_model=model)]
    )


@pytest.fixture
def lossy_schema_reader(monkeypatch):
    """Reproduce the old reader independently of today's lossless reader."""
    from edsl.questions import QuestionPydantic

    read = QuestionPydantic._create_model_from_schema

    def legacy_read(schema):
        schema = copy.deepcopy(schema)
        schema["required"].sort()
        for field in schema["properties"].values():
            field.pop("enum", None)
        return read(schema)

    monkeypatch.setattr(
        QuestionPydantic, "_create_model_from_schema", staticmethod(legacy_read)
    )


def test_a_question_that_reading_the_package_reorders_still_counts_as_the_same(
    tmp_path, coop, monkeypatch, lossy_schema_reader
):
    from pydantic import BaseModel

    class Person(BaseModel):
        name: str
        age: int

    # Reading the package back gives ``required`` as [age, name]; the files and
    # Coop both hold [name, age]. Only the files are compared.
    package_path = _linked_package(tmp_path, _pydantic_survey(Person), "survey.ep")
    reread = Survey.git.load(package_path, sync_coop=False)
    assert reread.to_dict() != _pydantic_survey(Person).to_dict()

    _load_makes_no_commit(monkeypatch, coop, package_path, _pydantic_survey(Person))


def test_a_coop_change_that_reading_the_package_would_hide_is_copied_in(
    tmp_path, coop, git_host, monkeypatch, lossy_schema_reader
):
    from typing import Literal

    from pydantic import BaseModel

    def model(annotation):  # the same model name on both sides
        return type("Choice", (BaseModel,), {"__annotations__": {"choice": annotation}})

    Strict, Loose = model(Literal["yes", "no"]), model(str)
    package_path = tmp_path / "survey.ep"
    strict = _pydantic_survey(Strict)
    strict.git.save(package_path)
    strict.git.coop_push()
    question_file = "questions/000001.json"
    assert "enum" in (_unpacked(package_path) / question_file).read_text()
    # Reading the commit drops the enum, so the object read from HEAD looks
    # like Coop's new one; the committed file does not.
    _coop_serves(
        monkeypatch, coop, Survey, _pydantic_survey(Loose), "2026-12-05T10:00:00+00:00"
    )

    code, out = _ep("pull", package_path)

    assert code == 0, out
    assert out["data"]["operation"] == "updated"
    assert "enum" not in (_unpacked(package_path) / question_file).read_text()

    code, out = _ep("push", package_path)

    assert code == 0, out
    assert "enum" not in json.dumps(coop["patched"][-1].to_dict())
    assert "enum" not in (_unpacked(package_path) / question_file).read_text()


def _git_folder(worktree: Path) -> dict:
    """Every file in the package's git folder, with its bytes."""
    git_dir = worktree / ".git"
    return {
        file.relative_to(git_dir).as_posix(): file.read_bytes()
        for file in git_dir.rglob("*")
        if file.is_file()
    }


def test_the_comparison_changes_nothing_in_the_package(tmp_path, coop, monkeypatch):
    package_path = _linked_package(tmp_path, Survey.example(), "survey.ep")
    survey = Survey.git.load(package_path, sync_coop=False)
    worktree = survey.git.worktree_path
    files = {f.name: f.read_bytes() for f in worktree.rglob("*.json")}
    before = _git_folder(worktree)
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    changed = Survey.example()
    changed.name = "changed on coop"

    assert survey.git._coop_object_changes_nothing(Survey.example()) is True
    assert survey.git._coop_object_changes_nothing(changed) is False

    # Index, HEAD, refs and objects are byte for byte as they were.
    assert _git_folder(worktree) == before

    def fails_midway(path):  # after Coop's object is written to the scratch
        raise OSError("disk full")

    monkeypatch.setattr(gitpkg, "record_object_uuid", fails_midway)

    assert survey.git._coop_object_changes_nothing(Survey.example()) is False

    # The same after a failure midway; the checkout is as it was and no
    # scratch folder is left behind.
    assert _git_folder(worktree) == before
    assert {f.name: f.read_bytes() for f in worktree.rglob("*.json")} == files
    assert gitpkg.status_lines(worktree) == []
    assert list(tmp_path.glob("edsl-coop-sync-*")) == []


@pytest.mark.parametrize("mode", ["120000", "160000"])
def test_a_committed_symlink_or_submodule_is_never_written_out(
    tmp_path, coop, monkeypatch, mode
):
    from edsl.surveys import survey_git

    package_path = _linked_package(tmp_path, Survey.example(), "survey.ep")
    outside = tmp_path / "outside.json"
    outside.write_text("mine")

    def add_entry(worktree):
        blob = subprocess.run(
            ["git", "-C", str(worktree), "hash-object", "-w", "--stdin"],
            input=str(outside), text=True, capture_output=True, check=True,
        ).stdout.strip()
        sha = blob if mode == "120000" else gitpkg.head_commit(worktree)
        gitpkg.git(
            worktree, "update-index", "--add", "--cacheinfo", f"{mode},{sha},metadata/name.json"
        )
        subprocess.run(
            ["git", "-C", str(worktree), "-c", "user.name=T",
             "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "hostile entry"],
            check=True,
        )

    worktree = _unpacked(package_path)
    add_entry(worktree)
    gitpkg.pack_package_archive(worktree, package_path, package_suffix=".ep")
    writes = []
    monkeypatch.setattr(
        survey_git, "_write_survey", lambda path, obj, **kwargs: writes.append(path) or {}
    )
    survey = Survey.example()  # its accessor is made after the writer is replaced
    survey.git.path = package_path
    survey.git._worktree = Survey.git._open_worktree(package_path)
    named = Survey.example()
    named.name = "a name"  # its writer would write metadata/name.json

    assert survey.git._coop_object_changes_nothing(named) is False

    assert writes == []
    assert outside.read_text() == "mine"


def _binary_and_odd_names(worktree):
    for name in ("donn\u00e9es \t \u00fcn\u00ef.bin", "-rf.bin", '"quoted".bin', "sub dir/\u65e5\u672c.dat"):
        (worktree / name).parent.mkdir(exist_ok=True)
        (worktree / name).write_bytes(bytes(range(256)) * 4)


def _attributes(worktree):
    (worktree / ".gitattributes").write_text(
        "* text eol=crlf\n*.json filter=nosuch\nquestions/* export-ignore\n*.bin binary\n"
    )


def _nothing(worktree):
    pass


@pytest.mark.parametrize(
    "committed, git_config, ignore",
    [
        (_binary_and_odd_names, "", ""),
        (_attributes, "", ""),
        (_nothing, "[core]\n\tautocrlf = true\n", ""),
        (_nothing, "[core]\n\tautocrlf = input\n", ""),
        (_nothing, "", "*\n"),
    ],
    ids=["binary-and-odd-names", "gitattributes", "autocrlf-true",
         "autocrlf-input", "gitignore-everything"],
)
def test_the_same_content_is_the_same_whatever_git_is_told(
    tmp_path, coop, monkeypatch, committed, git_config, ignore
):
    package_path = _linked_package(tmp_path, Survey.example(), "survey.ep")
    _commit_into(package_path, committed)
    (tmp_path / "ignore").write_text(ignore)
    (tmp_path / "gitconfig").write_text(
        git_config + f"[core]\n\texcludesFile = {tmp_path / 'ignore'}\n"
    )
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gitconfig"))

    _load_makes_no_commit(monkeypatch, coop, package_path, Survey.example())


def test_a_scratch_folder_inside_another_checkout_leaves_that_checkout_alone(
    tmp_path, coop, monkeypatch
):
    package_path = _linked_package(tmp_path, Survey.example(), "survey.ep")
    outer = tmp_path / "outer"
    (outer / "tmp").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(outer)], check=True)
    outer_git = _git_folder(outer)
    monkeypatch.setattr(tempfile, "tempdir", str(outer / "tmp"))

    _load_makes_no_commit(monkeypatch, coop, package_path, Survey.example())

    assert _git_folder(outer) == outer_git


def test_a_file_the_writer_deletes_counts_as_a_change(tmp_path, coop, monkeypatch):
    from edsl.questions import QuestionFreeText

    first = QuestionFreeText(question_name="first", question_text="First?")
    second = QuestionFreeText(question_name="second", question_text="Second?")
    package_path = _linked_package(tmp_path, Survey([first, second]), "survey.ep")

    loaded = _load_commits(monkeypatch, coop, package_path, Survey([first]))

    assert loaded.question_names == ["first"]
    assert not (_unpacked(package_path) / "questions" / "000002.json").exists()


def test_a_hidden_tracked_file_that_differs_counts_as_a_change(
    tmp_path, coop, monkeypatch
):
    package_path = _linked_package(tmp_path, Survey.example(), "survey.ep")
    _commit_into(
        package_path,
        lambda worktree: (worktree / ".gitattributes").write_text(
            "questions/* export-ignore\n"
        ),
    )
    changed = Survey.example()
    changed.questions[0].question_text = "A different question?"
    (tmp_path / "ignore").write_text("questions/\n*.json\n")
    (tmp_path / "gitconfig").write_text(
        f"[core]\n\texcludesFile = {tmp_path / 'ignore'}\n"
    )
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gitconfig"))

    _load_commits(monkeypatch, coop, package_path, changed)


def test_a_manifest_without_its_object_uuid_gets_it_committed_as_on_main(
    tmp_path, coop, monkeypatch
):
    package_path = _linked_package(
        tmp_path, Survey.example(), "survey.ep", record_uuid=False
    )

    _load_commits(monkeypatch, coop, package_path, Survey.example())

    assert gitpkg.read_manifest_file(_unpacked(package_path))["object_uuid"]


# --- The manifest exception is the top-level manifest.json, compared as JSON --


def test_a_row_file_named_manifest_json_is_content_and_keeps_its_json_type(
    tmp_path, coop, git_host, monkeypatch
):
    from edsl import Scenario, ScenarioList

    package_path = _linked_package(
        tmp_path, ScenarioList([Scenario({"flag": True})]), "rows.ep"
    )

    def name_the_row_manifest(worktree):
        (row,) = (worktree / "scenarios").glob("*.json")
        row.rename(worktree / "scenarios" / "manifest.json")
        manifest = json.loads((worktree / "manifest.json").read_text())
        manifest["scenario_order"] = ["manifest"]
        (worktree / "manifest.json").write_text(json.dumps(manifest))

    _commit_into(package_path, name_the_row_manifest)
    worktree = _unpacked(package_path)
    assert json.loads((worktree / "scenarios" / "manifest.json").read_text()) == {
        "flag": True
    }
    object_uuid = json.loads((worktree / "coop_info.json").read_text())["uuid"]
    repo = _repo(git_host, object_uuid)
    repo.parent.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", "--bare", str(repo)], check=True)
    head = _package_head(package_path)
    # A collaborator changed the boolean to an integer on Coop.
    _coop_serves(
        monkeypatch, coop, ScenarioList, ScenarioList([Scenario({"flag": 1})]),
        "2026-12-05T10:00:00+00:00",
    )

    code, out = _ep("pull", package_path)

    assert code == 0, out
    worktree = _unpacked(package_path)
    assert gitpkg.git(worktree, "rev-parse", "HEAD~1", capture=True).strip() == head
    assert not (worktree / SYNC_FILE).exists()
    assert (worktree / "scenarios" / "manifest.json").read_text() == '{\n  "flag": 1\n}\n'

    ScenarioList.git.load(package_path).git.coop_push()

    (row,) = coop["patched"][-1]
    assert row["flag"] == 1 and type(row["flag"]) is int


def test_a_top_level_manifest_differing_only_in_edsl_version_makes_no_commit(
    tmp_path, coop, git_host, monkeypatch
):
    package_path, _, _ = _pushed_package(tmp_path, coop, git_host)
    _without_a_git_repo(package_path)

    def another_edsl_wrote_it(worktree):
        manifest = json.loads((worktree / "manifest.json").read_text())
        manifest["edsl_version"] = "0.0.1.other"
        (worktree / "manifest.json").write_text(json.dumps(manifest))

    _commit_into(package_path, another_edsl_wrote_it)

    _load_makes_no_commit(monkeypatch, coop, package_path, Survey.example())


# --- Only the five types skip on the private record --------------------------


def test_results_with_a_matching_record_still_download(tmp_path, coop, monkeypatch):
    from edsl import Results

    package_path = _linked_package(tmp_path, Results.example(), "results.ep")
    head = _package_head(package_path)
    time = "2026-12-05T10:00:00+00:00"

    def plant(worktree):
        (worktree / SYNC_FILE).parent.mkdir(parents=True)
        (worktree / SYNC_FILE).write_text(
            json.dumps(
                {"last_updated_ts": time, "coop_info_sha256": _coop_info_sha256(worktree)}
            )
        )

    _repack_with(package_path, plant)
    same = Results.git.load(package_path, sync_coop=False)
    downloads = _coop_serves(monkeypatch, coop, Results, same, time)

    Results.git.load(package_path)

    assert len(downloads) == 1
    worktree = _unpacked(package_path)
    assert gitpkg.git(worktree, "rev-parse", "HEAD~1", capture=True).strip() == head
    assert json.loads((worktree / "coop_info.json").read_text())["last_updated_ts"] == time


def test_a_dirty_checkout_takes_the_committing_sync_and_is_left_clean(
    tmp_path, coop, monkeypatch
):
    package_path = _linked_package(tmp_path, Survey.example(), "survey.ep")
    _repack_with(package_path, lambda worktree: (worktree / "notes.txt").write_text("x"))
    assert gitpkg.status_lines(_unpacked(package_path)) == ["?? notes.txt"]

    loaded = _load_commits(monkeypatch, coop, package_path, Survey.example())

    assert gitpkg.status_lines(_unpacked(package_path)) == []
    loaded.name = "a local edit"
    loaded.git.save(message="local edit")  # ensure_clean runs here
    assert gitpkg.status_lines(_unpacked(package_path)) == []
    assert Survey.git.load(package_path, sync_coop=False).name == "a local edit"


# --- One last-synced time: a record that counts replaces the tracked time ----


def test_a_record_replaces_the_tracked_time(
    tmp_path, coop, git_host, monkeypatch
):
    t0, t1 = "2026-12-01T10:00:00+00:00", "2026-12-02T10:00:00+00:00"
    coop["last_updated_ts"] = t0
    package_path, editor_path, repo = _package_and_editor(tmp_path, coop, git_host)

    def tracked_time():
        info = json.loads((_unpacked(package_path) / "coop_info.json").read_text())
        return info.get("last_updated_ts")

    # Production and staging both hold A at t0, under the same uuid.
    if tracked_time() != t0:
        Survey.git.load(package_path, sync_coop=False).git.coop_pull()
        Survey.git.load(package_path, sync_coop=False).git.push(
            remote=gitpkg.REMOTE_NAME
        )
        Survey.git.load(editor_path, sync_coop=False).git.pull(
            remote=gitpkg.REMOTE_NAME
        )
    assert tracked_time() == t0
    downloads = _coop_serves(monkeypatch, coop, Survey, Survey.example(), t0)
    _ep("pull", package_path)
    assert downloads == []  # with no record the tracked time still skips

    # The editor saves B on production at t1; the pull records t1.
    b = _editor_saves(editor_path, "B")
    _coop_serves(monkeypatch, coop, Survey, b, t1)
    code, out = _ep("pull", package_path)
    assert code == 0, out
    head = _package_head(package_path)
    assert head == _head(repo)
    assert _sync_record(package_path) == {"last_updated_ts": t1}
    assert tracked_time() == t0

    # Staging still reports t0: the tracked time, but not the last sync.
    downloads = _coop_serves(monkeypatch, coop, Survey, Survey.example(), t0)
    patched = len(coop["patched"])

    code, out = _ep("push", package_path)

    # So the push asks for A to be put in the repo, and stops before it covers A.
    assert out["error"]["code"] == "PUSH_STOPPED"
    assert len(coop["patched"]) == patched
    assert _package_head(package_path) == head

    code, out = _ep("pull", package_path)

    assert code == 0, out
    assert _package_head(package_path) == _head(repo) != head
    assert Survey.git.load(package_path, sync_coop=False).name is None  # A
    assert _sync_record(package_path) == {"last_updated_ts": t0}

    # Back on production at t1: the replaced record no longer skips.
    caught_up = len(coop["caught_up"])
    _coop_serves(monkeypatch, coop, Survey, b, t1)
    _ep("pull", package_path)
    assert len(coop["caught_up"]) == caught_up + 1
    assert _sync_record(package_path) == {"last_updated_ts": t1}


# --- The record counts only for the coop_info.json it was recorded against ---


def test_a_record_does_not_outlive_a_coop_pull_from_another_server(
    tmp_path, coop, git_host, monkeypatch
):
    package_path, _, _ = _pushed_package(tmp_path, coop, git_host)
    _without_a_git_repo(package_path)
    production_time = "2026-12-05T10:00:00+00:00"
    _coop_serves(monkeypatch, coop, Survey, Survey.example(), production_time)
    _ep("pull", package_path)
    assert _sync_record(package_path) == {"last_updated_ts": production_time}

    on_staging = Survey.example()
    on_staging.name = "staging's survey"
    _coop_serves(monkeypatch, coop, Survey, on_staging, "2026-12-06T10:00:00+00:00")
    Survey.git.load(package_path, sync_coop=False).git.coop_pull(
        expected_parrot_url="https://staging.example.invalid"
    )
    head = _package_head(package_path)
    assert Survey.git.load(package_path, sync_coop=False).name == "staging's survey"

    # Back on production, whose time is the recorded one.
    downloads = _coop_serves(monkeypatch, coop, Survey, Survey.example(), production_time)

    code, out = _ep("pull", package_path)

    assert code == 0, out
    assert len(downloads) == 1
    assert out["data"]["operation"] == "updated"
    worktree = _unpacked(package_path)
    assert gitpkg.git(worktree, "rev-parse", "HEAD~1", capture=True).strip() == head
    assert Survey.git.load(package_path, sync_coop=False).name is None
    assert (
        json.loads((worktree / "coop_info.json").read_text())["last_updated_ts"]
        == production_time
    )


def test_a_record_does_not_outlive_a_coop_info_json_that_git_replaced(
    tmp_path, coop, git_host, monkeypatch
):
    package_path, _, _ = _pushed_package(tmp_path, coop, git_host)
    _without_a_git_repo(package_path)
    time = "2026-12-05T10:00:00+00:00"
    downloads = _coop_serves(monkeypatch, coop, Survey, Survey.example(), time)
    _ep("pull", package_path)
    _ep("pull", package_path)
    assert len(downloads) == 1
    stale = json.loads((_unpacked(package_path) / SYNC_FILE).read_text())

    def another_copys_push(worktree):
        info = json.loads((worktree / "coop_info.json").read_text())
        info["last_updated_ts"] = "2026-12-04T10:00:00+00:00"
        (worktree / "coop_info.json").write_text(json.dumps(info))

    _commit_into(package_path, another_copys_push)
    worktree = _unpacked(package_path)
    assert json.loads((worktree / SYNC_FILE).read_text()) == stale
    assert stale["coop_info_sha256"] != _coop_info_sha256(worktree)

    Survey.git.load(package_path)  # Coop's time equals the old record's

    assert len(downloads) == 2
    assert _sync_record(package_path) == {"last_updated_ts": time}
