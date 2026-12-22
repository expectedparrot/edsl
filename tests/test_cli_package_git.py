"""ep push/clone/pull/log/delete with a package's obj-<uuid> git repo."""

import hashlib
import json
import shutil
import subprocess
import uuid
from pathlib import Path
from urllib.parse import urlsplit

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
    once set, and whatever is in ``metadata``; ``calls`` records what it was asked."""
    calls = {
        "push": [], "requests": [], "deleted": [], "make_repo": True,
        "last_updated_ts": None, "metadata": {}, "patch": [],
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
            return {**metadata, **calls["metadata"]}

        def get(self, url_or_uuid):
            return Survey.example()

        def patch(self, url_or_uuid, **kwargs):
            calls["patch"].append(kwargs)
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
    on_coop = Survey.example()
    on_coop.name = "renamed again on coop, with no git commit"
    _coop_has_a_newer_version(monkeypatch, coop, on_coop)

    code, out = _ep("pull", tmp_path / "copy.ep")

    assert code == 0, out
    assert out["data"]["git"]["commit"] == _head(repo)
    assert out["data"]["result"] is not None
    assert out["data"]["operation"] == "updated"
    worktree = _unpacked(tmp_path / "copy.ep")
    assert gitpkg.git(worktree, "rev-parse", "HEAD~1", capture=True).strip() == _head(repo)
    assert Survey.git.load(tmp_path / "copy.ep", sync_coop=False).name == on_coop.name
    assert _committed_coop_info(worktree)["last_updated_ts"] == coop["last_updated_ts"]
    assert _sync_record(worktree) is None  # coop_info.json holds the time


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


# --- ep pull adds no commit of its own for the sync time -------------------

SYNC_FILE = Path(".git") / "edsl" / "coop_sync.json"


def _unpacked(package_path: Path) -> Path:
    return gitpkg.unpack_package_archive(package_path, package_suffix=".ep")


def _sync_record(worktree: Path):
    """The recorded time, if it counts: the record names the SHA-256 of the
    binding fields of the coop_info.json now in the checkout."""
    path = worktree / SYNC_FILE
    if not path.exists():
        return None
    record = json.loads(path.read_text())
    assert set(record) == {"last_updated_ts", "coop_info_sha256"}
    info = worktree / "coop_info.json"
    if not info.exists():
        return None
    values = json.loads(info.read_bytes())
    # A null key is an absent one. The URLs count for the set of distinct
    # servers they name; a path counts only when the object is fetched by it
    # (no uuid; for alias_url, no url either).
    binding = {}
    if values.get("last_updated_ts") is not None:
        binding["last_updated_ts"] = values["last_updated_ts"]
    if values.get("uuid"):
        binding["uuid"] = values["uuid"]
    by_path = "uuid" not in binding
    servers = {}
    for key in ("url", "alias_url"):
        if not values.get(key):
            continue
        text = str(values[key]).strip()
        parts = urlsplit(text)
        if parts.hostname:
            port = None if parts.port == {"http": 80, "https": 443}.get(parts.scheme.lower()) else parts.port
            server = [parts.scheme.lower(), parts.hostname.rstrip("."), port]
            if by_path:
                binding["path"] = {key: parts.path.rstrip("/")}
        else:
            server = text
        servers[json.dumps(server)] = server
        by_path = False
    if servers:
        binding["servers"] = [servers[name] for name in sorted(servers)]
    canonical = json.dumps(binding, sort_keys=True, separators=(",", ":"))
    if record["coop_info_sha256"] != hashlib.sha256(canonical.encode()).hexdigest():
        return None
    return {"last_updated_ts": record["last_updated_ts"]}


def _committed_coop_info(worktree: Path) -> dict:
    return gitpkg.read_json_at_ref(worktree, "coop_info.json", "HEAD")


def _commit_count(worktree: Path) -> int:
    return int(gitpkg.git(worktree, "rev-list", "--count", "HEAD", capture=True))


def _coop_serves(monkeypatch, coop, cls, obj, ts):
    """Coop's time moves to ``ts`` and Coop holds ``obj``. Returns the list of
    identifiers that were downloaded."""
    coop["last_updated_ts"] = ts
    downloads = []

    def pull(klass, url_or_uuid, expected_parrot_url=None):
        downloads.append(str(url_or_uuid))
        return klass.from_dict(obj.to_dict())

    monkeypatch.setattr(cls, "pull", classmethod(pull))
    return downloads


def _editor_saves(editor_path, coop, monkeypatch, name, ts, edsl_version=None):
    """A save in the collaborative editor: a commit that changes the object,
    pushed to the object's repo with plain git, and Coop's time moves."""
    import edsl

    survey = Survey.git.load(editor_path, sync_coop=False)
    survey.name = name
    with monkeypatch.context() as patch:
        if edsl_version:
            patch.setattr(edsl, "__version__", edsl_version)
        survey.git.save(message=f"Editor save: {name}", sync_coop=False)
    survey.git.push(remote=gitpkg.REMOTE_NAME)
    return _coop_serves(monkeypatch, coop, Survey, survey, ts)


def _package_and_editor(tmp_path, coop, git_host):
    package_path, _, repo = _pushed_package(tmp_path, coop, git_host)
    editor_path = tmp_path / "editor.ep"
    code, out = _ep("clone", f"file://{repo}", "--path", editor_path)
    assert code == 0, out
    return package_path, editor_path, repo


@pytest.mark.parametrize("editor_version", [None, "0.0.1+editor"])
def test_pulls_after_editor_saves_add_no_commit_and_keep_fast_forwarding(
    tmp_path, coop, git_host, monkeypatch, editor_version
):
    package_path, editor_path, repo = _package_and_editor(tmp_path, coop, git_host)
    assert _sync_record(_unpacked(package_path)) is None

    pulls = []
    for n in (1, 2, 3):
        downloads = _editor_saves(
            editor_path, coop, monkeypatch, f"edit {n}",
            f"2026-12-22T10:00:0{n}+00:00", edsl_version=editor_version,
        )

        code, out = _ep("pull", package_path)

        # On main the second pull fails here: the first left a sync commit.
        assert code == 0, out
        pulls.append((n, out["data"], len(downloads), _unpacked(package_path), _head(repo)))

    for n, data, downloaded, worktree, remote_head in pulls:
        assert data["operation"] == "updated"  # git brought the edit
        assert data["result"] is None and downloaded == 1
        # No commit the remote lacks.
        assert gitpkg.head_commit(worktree) == remote_head == data["commit"]
        assert Survey.git._spec.read(worktree, "HEAD").name == f"edit {n}"
        assert _sync_record(worktree) == {
            "last_updated_ts": f"2026-12-22T10:00:0{n}+00:00"
        }
        assert "last_updated_ts" not in _committed_coop_info(worktree)
        if editor_version:
            assert gitpkg.read_json_at_ref(worktree, "manifest.json", "HEAD")[
                "edsl_version"
            ] == editor_version

    code, out = _ep("pull", package_path)

    assert code == 0, out
    assert out["data"]["operation"] == "unchanged"
    assert len(downloads) == 1  # the fourth pull downloads nothing
    assert gitpkg.head_commit(_unpacked(package_path)) == _head(repo)


def test_a_package_with_no_sync_file_uses_coop_info_then_gets_the_file(
    tmp_path, coop, git_host, monkeypatch
):
    coop["last_updated_ts"] = "2026-12-22T09:00:00+00:00"
    package_path, _, repo = _pushed_package(tmp_path, coop, git_host)
    worktree = _unpacked(package_path)
    assert _committed_coop_info(worktree)["last_updated_ts"] == coop["last_updated_ts"]
    assert _sync_record(worktree) is None
    downloads = _coop_serves(
        monkeypatch, coop, Survey, Survey.example(), coop["last_updated_ts"]
    )

    code, out = _ep("pull", package_path)  # same time as coop_info.json

    assert code == 0, out
    assert downloads == [] and _sync_record(_unpacked(package_path)) is None

    coop["last_updated_ts"] = "2026-12-22T09:30:00+00:00"  # same content, new time
    code, out = _ep("pull", package_path)

    assert code == 0, out
    # The commit did not move, so nothing is reported as updated.
    assert out["data"]["operation"] == "unchanged" and out["data"]["result"] is None
    worktree = _unpacked(package_path)
    assert len(downloads) == 1 and gitpkg.head_commit(worktree) == _head(repo)
    assert _sync_record(worktree) == {"last_updated_ts": "2026-12-22T09:30:00+00:00"}
    assert _committed_coop_info(worktree)["last_updated_ts"] == "2026-12-22T09:00:00+00:00"


def test_the_sync_file_survives_save_copy_and_reopen_untracked_and_clean(
    tmp_path, coop, git_host, monkeypatch
):
    package_path, _, _ = _pushed_package(tmp_path, coop, git_host)
    # Stored and compared exactly as Coop returned it: no trimming.
    ts = " 2026-12-22T10:00:00.000000+00:00 "
    downloads = _coop_serves(monkeypatch, coop, Survey, Survey.example(), ts)
    assert _ep("pull", package_path)[0] == 0

    copy_path = tmp_path / "copied.ep"
    shutil.copy(package_path, copy_path)
    survey = Survey.git.load(copy_path)  # reopen; syncs, and downloads nothing
    worktree = survey.git.worktree_path
    assert _sync_record(worktree) == {"last_updated_ts": ts}
    assert gitpkg.status_lines(worktree) == []
    gitpkg.ensure_clean(worktree, "save")
    assert "coop_sync" not in gitpkg.git(worktree, "ls-files", capture=True)
    survey.name = "saved locally"
    assert survey.git.save(message="local edit")["status"] == "ok"

    reopened = Survey.git.load(copy_path)
    assert reopened.name == "saved locally"
    assert _sync_record(reopened.git.worktree_path) == {"last_updated_ts": ts}
    assert "coop_sync" not in gitpkg.git(
        reopened.git.worktree_path, "ls-tree", "-r", "--name-only", "HEAD", capture=True
    )
    assert len(downloads) == 1

    coop["last_updated_ts"] = ts.strip()  # a different string is a different time
    Survey.git.load(package_path)
    assert len(downloads) == 2


def test_a_push_to_a_second_server_syncs_from_it_first_as_on_main(
    tmp_path, coop, git_host, monkeypatch
):
    """Production and staging hold survey A under one uuid at T0. The editor
    saves B on production at T1 and ``ep pull`` records T1. There is one
    last-synced time, T1: staging's T0 is not it, so the push syncs first."""
    coop["last_updated_ts"] = "T0"
    package_path, editor_path, repo = _package_and_editor(tmp_path, coop, git_host)
    survey_a = Survey.git.load(package_path, sync_coop=False)
    _editor_saves(editor_path, coop, monkeypatch, "B", "T1")
    code, out = _ep("pull", package_path)
    assert code == 0, out
    worktree = _unpacked(package_path)
    assert Survey.git._spec.read(worktree, "HEAD").name == "B"
    assert _sync_record(worktree) == {"last_updated_ts": "T1"}
    assert _committed_coop_info(worktree)["last_updated_ts"] == "T0"  # stale
    commits = _commit_count(worktree)

    # The staging profile: the same uuid, still survey A at T0.
    downloads = _coop_serves(monkeypatch, coop, Survey, survey_a, "T0")
    patched = len(coop["patch"])

    code, out = _ep("push", package_path)

    assert code == 0, out
    # The load before the push downloaded staging's object and committed it,
    # as main does; B was not sent over A unseen.
    assert len(downloads) == 1
    assert [call["value"].name for call in coop["patch"][patched:]] == [survey_a.name]
    worktree = _unpacked(package_path)
    assert _commit_count(worktree) == commits + 1
    assert Survey.git._spec.read(worktree, "HEAD").name == survey_a.name
    assert _committed_coop_info(worktree)["last_updated_ts"] == "T0"
    assert _sync_record(worktree) is None  # coop_info.json was rewritten


def _synced_object(tmp_path, coop, git_host, monkeypatch, on_coop=None, ts="T1"):
    """A pushed package, loaded without syncing, with Coop's time moved."""
    package_path, object_uuid, repo = _pushed_package(tmp_path, coop, git_host)
    survey = Survey.git.load(package_path, sync_coop=False)
    downloads = _coop_serves(monkeypatch, coop, Survey, on_coop or Survey.example(), ts)
    return survey, downloads, object_uuid


def test_sync_compares_the_committed_object_and_refreshes_the_one_in_memory(
    tmp_path, coop, git_host, monkeypatch
):
    survey, downloads, _ = _synced_object(tmp_path, coop, git_host, monkeypatch)
    head = survey.git.commit
    survey.name = "unsaved edit"

    info = survey.git.save(message="my edit")  # syncs first

    # HEAD equalled Coop, whatever was in memory: no sync commit. As on main,
    # the object in memory was replaced with Coop's, so nothing was left to save.
    assert len(downloads) == 1 and survey.name != "unsaved edit"
    worktree = survey.git.worktree_path
    assert info["status"] == "unchanged" and gitpkg.head_commit(worktree) == head
    assert _sync_record(worktree) == {"last_updated_ts": "T1"}


def test_a_save_after_a_no_commit_sync_commits_no_bare_edsl_version_change(
    tmp_path, coop, git_host, monkeypatch
):
    """The editor's commit was written by another EDSL version. The sync inside
    save makes no commit and replaces the rename with Coop's survey; the local
    ``edsl_version`` alone is not committed under the user's message."""
    package_path, editor_path, repo = _package_and_editor(tmp_path, coop, git_host)
    survey = Survey.git.load(package_path, sync_coop=False)
    downloads = _editor_saves(
        editor_path, coop, monkeypatch, "edited in the editor", "T1",
        edsl_version="0.0.1+editor",
    )
    survey.git.pull(remote=gitpkg.REMOTE_NAME)
    worktree = survey.git.worktree_path
    assert gitpkg.head_commit(worktree) == _head(repo)
    survey.name = "renamed in memory"

    info = survey.git.save(message="Rename survey")

    assert len(downloads) == 1 and survey.name == "edited in the editor"
    assert info["status"] == "unchanged" and info["commit"] == _head(repo)
    assert gitpkg.head_commit(worktree) == _head(repo)
    assert gitpkg.status_lines(worktree) == []
    assert gitpkg.read_manifest_file(worktree)["edsl_version"] == "0.0.1+editor"
    assert _sync_record(worktree) == {"last_updated_ts": "T1"}
    assert gitpkg.head_commit(_unpacked(package_path)) == _head(repo)

    # A real difference after that sync still commits.
    survey.name = "renamed again"
    assert survey.git.save(message="Rename survey")["status"] == "ok"
    assert Survey.git._spec.read(worktree, "HEAD").name == "renamed again"


def test_a_stale_copy_sharing_the_checkout_is_refreshed_before_it_pushes(
    tmp_path, coop, git_host, monkeypatch
):
    import copy

    package_path, editor_path, repo = _package_and_editor(tmp_path, coop, git_host)
    stale = Survey.git.load(package_path, sync_coop=False)
    other = copy.deepcopy(stale)
    assert other.git.worktree_path == stale.git.worktree_path
    _editor_saves(editor_path, coop, monkeypatch, "edited by a collaborator", "T1")
    other.git.pull(remote=gitpkg.REMOTE_NAME)  # the checkout now holds the edit

    stale.git.coop_push()

    assert coop["patch"][-1]["value"].name == "edited by a collaborator"
    committed = Survey.git._spec.read(stale.git.worktree_path, "HEAD")
    assert committed.name == "edited by a collaborator"


def test_sync_commits_coops_object_when_only_the_one_in_memory_matches_it(
    tmp_path, coop, git_host, monkeypatch
):
    on_coop = Survey.example()
    on_coop.name = "changed on coop"
    survey, _, _ = _synced_object(tmp_path, coop, git_host, monkeypatch, on_coop)
    head = survey.git.commit
    survey.name = "changed on coop"  # in memory only; HEAD still differs

    info = survey.git._coop_pull_if_remote_updated()

    assert info["status"] == "ok" and info["commit"] != head
    worktree = survey.git.worktree_path
    assert _committed_coop_info(worktree)["last_updated_ts"] == "T1"
    assert _sync_record(worktree) is None


def test_sync_sees_a_changed_question_despite_a_global_gitignore(
    tmp_path, coop, git_host, monkeypatch
):
    on_coop = Survey.example()
    on_coop.questions[0].question_text = "Changed on Coop?"
    survey, _, _ = _synced_object(tmp_path, coop, git_host, monkeypatch, on_coop)
    (tmp_path / "ignore").write_text("questions/\nmetadata/\n*.json\n")
    (tmp_path / "gitconfig").write_text(f"[core]\n\texcludesFile = {tmp_path / 'ignore'}\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gitconfig"))

    info = survey.git._coop_pull_if_remote_updated()

    assert info is not None and info["status"] == "ok"
    assert _sync_record(survey.git.worktree_path) is None


def _bound_to_coop(obj, path, coop_info):
    obj.git.save(path, sync_coop=False)
    obj.git._write_coop_info_and_commit(coop_info, message="Bind to Coop")
    return obj.git.commit


def test_sync_of_an_agent_list_with_the_same_agents_adds_no_commit(
    tmp_path, coop, monkeypatch
):
    # AgentList writes its directory name into README.md, and a reopened
    # package is unpacked into a directory with a new name, as in `ep pull`.
    from edsl import AgentList

    agents = AgentList.example()
    head = _bound_to_coop(agents, tmp_path / "agents.ep", {"uuid": "a-uuid", "owner_username": "tester"})
    agents = AgentList.git.load(tmp_path / "agents.ep", sync_coop=False)
    downloads = _coop_serves(monkeypatch, coop, AgentList, AgentList.example(), "T1")

    assert agents.git._coop_pull_if_remote_updated() is None

    assert downloads == ["a-uuid"]
    worktree = _unpacked(tmp_path / "agents.ep")
    assert gitpkg.head_commit(worktree) == head
    assert _sync_record(worktree) == {"last_updated_ts": "T1"}


def test_sync_of_results_still_commits_because_the_files_lack_the_cache(
    tmp_path, coop, monkeypatch
):
    from edsl import Results

    results = Results.example()
    head = _bound_to_coop(results, tmp_path / "results.ep", {"uuid": "r-uuid", "owner_username": "tester"})
    coop["last_updated_ts"] = "T1"
    monkeypatch.setattr(
        Results, "pull", classmethod(lambda cls, url_or_uuid, expected_parrot_url=None: results)
    )

    info = results.git._coop_pull_if_remote_updated()

    worktree = _unpacked(tmp_path / "results.ep")
    assert info is not None and gitpkg.head_commit(worktree) != head
    assert _committed_coop_info(worktree)["last_updated_ts"] == "T1"
    assert _sync_record(worktree) is None


def test_sync_commits_coop_info_when_metadata_a_person_sets_changed(
    tmp_path, coop, git_host, monkeypatch
):
    survey, _, _ = _synced_object(tmp_path, coop, git_host, monkeypatch)
    head = survey.git.commit
    coop["metadata"] = {"description": "Set on the website", "visibility": "public"}

    info = survey.git._coop_pull_if_remote_updated()

    worktree = survey.git.worktree_path
    assert info["status"] == "ok" and gitpkg.head_commit(worktree) != head
    committed = _committed_coop_info(worktree)
    assert committed["description"] == "Set on the website"
    assert committed["visibility"] == "public" and committed["last_updated_ts"] == "T1"
    assert _sync_record(worktree) is None


def test_sync_adds_no_commit_for_version_created_ts_or_unknown_metadata(
    tmp_path, coop, git_host, monkeypatch
):
    survey, _, _ = _synced_object(tmp_path, coop, git_host, monkeypatch)
    head = survey.git.commit
    coop["metadata"] = {"version": 7, "created_ts": "T0", "something_new": "x"}

    assert survey.git._coop_pull_if_remote_updated() is None

    worktree = survey.git.worktree_path
    assert gitpkg.head_commit(worktree) == head
    assert _sync_record(worktree) == {"last_updated_ts": "T1"}


def test_sync_of_an_alias_bound_package_downloads_by_the_returned_uuid(
    tmp_path, coop, monkeypatch
):
    survey = Survey.example()
    _bound_to_coop(survey, tmp_path / "survey.ep", {"alias_url": "https://ep.example/tester/my-survey"})
    coop["metadata"] = {"uuid": "11111111-2222-3333-4444-555555555555"}
    downloads = _coop_serves(monkeypatch, coop, Survey, Survey.example(), "T1")

    survey.git._coop_pull_if_remote_updated()

    assert downloads == ["11111111-2222-3333-4444-555555555555"]


@pytest.mark.parametrize(
    "content",
    ['{"last_updated_ts": 5}', '{"last_updated_ts": ["T1"]}', '["T1"]', '"T1"', "not json", ""],
)
def test_a_sync_file_that_does_not_hold_a_string_is_ignored(
    tmp_path, coop, git_host, monkeypatch, content
):
    survey, downloads, _ = _synced_object(tmp_path, coop, git_host, monkeypatch)
    sync_file = survey.git.worktree_path / SYNC_FILE
    sync_file.parent.mkdir(parents=True)
    sync_file.write_text(content)

    assert survey.git._coop_pull_if_remote_updated() is None

    assert len(downloads) == 1
    assert _sync_record(survey.git.worktree_path) == {"last_updated_ts": "T1"}


def test_sync_commits_as_before_when_the_time_cannot_be_recorded(
    tmp_path, coop, git_host, monkeypatch
):
    survey, _, _ = _synced_object(tmp_path, coop, git_host, monkeypatch)
    head = survey.git.commit
    (survey.git.worktree_path / SYNC_FILE.parent).write_text("in the way")

    info = survey.git._coop_pull_if_remote_updated()

    worktree = survey.git.worktree_path
    assert info is not None and gitpkg.head_commit(worktree) != head
    assert _committed_coop_info(worktree)["last_updated_ts"] == "T1"


# "T0": the explicit pull rewrites coop_info.json byte for byte as it was when
# the time was recorded, so the record's SHA-256 still matches.
@pytest.mark.parametrize("staging_ts", ["T2", "T0"])
def test_the_recorded_time_does_not_count_once_coop_info_is_rewritten(
    tmp_path, coop, monkeypatch, staging_ts
):
    production = Survey.example()
    staging = Survey.example()
    staging.name = "staging's survey"
    survey = Survey.example()
    # No git remote.
    _bound_to_coop(
        survey,
        tmp_path / "survey.ep",
        {"uuid": "u-1", "owner_username": "tester", "last_updated_ts": "T0"},
    )
    worktree = survey.git.worktree_path
    bound_info = (worktree / "coop_info.json").read_bytes()

    # 1. Production holds the same survey: no commit, T1 recorded privately.
    _coop_serves(monkeypatch, coop, Survey, production, "T1")
    assert survey.git._coop_pull_if_remote_updated() is None
    assert _sync_record(worktree) == {"last_updated_ts": "T1"}

    # 2. An explicit pull of the same uuid from staging commits its survey.
    _coop_serves(monkeypatch, coop, Survey, staging, staging_ts)
    survey.git.coop_pull(expected_parrot_url="https://staging.example")
    assert _committed_coop_info(worktree)["last_updated_ts"] == staging_ts
    assert ((worktree / "coop_info.json").read_bytes() == bound_info) == (
        staging_ts == "T0"
    )
    assert not (worktree / SYNC_FILE).exists()
    assert _sync_record(worktree) is None and survey.git._read_coop_sync_time() is None
    assert Survey.git.load(tmp_path / "survey.ep", sync_coop=False) == staging

    # 3. Back on production: its T1 is not a time this package is synced to.
    downloads = _coop_serves(monkeypatch, coop, Survey, production, "T1")
    head = survey.git.commit
    info = survey.git._coop_pull_if_remote_updated()

    assert len(downloads) == 1 and info is not None
    assert gitpkg.head_commit(worktree) != head
    assert _committed_coop_info(worktree)["last_updated_ts"] == "T1"
    assert Survey.git.load(tmp_path / "survey.ep", sync_coop=False) == production


def test_a_sync_file_that_cannot_be_removed_is_emptied_or_the_write_fails(
    tmp_path, coop, git_host, monkeypatch
):
    survey, _, _ = _synced_object(tmp_path, coop, git_host, monkeypatch)
    assert survey.git._coop_pull_if_remote_updated() is None
    worktree = survey.git.worktree_path
    sync_file = worktree / SYNC_FILE
    info = json.loads((worktree / "coop_info.json").read_text())
    unlink = Path.unlink

    def no_unlink(self, *args, **kwargs):
        if self == sync_file:
            raise PermissionError("cannot remove")
        return unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", no_unlink)

    survey.git._write_coop_info(info)  # the same bytes

    assert sync_file.read_text() == "{}\n"
    assert survey.git._read_coop_sync_time() is None

    write_text = Path.write_text

    def no_write(self, *args, **kwargs):
        if self == sync_file:
            raise PermissionError("cannot write")
        return write_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", no_write)
    with pytest.raises(PermissionError):
        survey.git._write_coop_info({**info, "description": "not written"})
    assert json.loads((worktree / "coop_info.json").read_text()) == info


def test_sync_repairs_a_manifest_object_uuid_that_differs_from_coops(
    tmp_path, coop, git_host, monkeypatch
):
    survey, downloads, object_uuid = _synced_object(tmp_path, coop, git_host, monkeypatch)
    worktree = survey.git.worktree_path
    head = survey.git.commit

    # The manifest already names Coop's uuid: no commit.
    assert survey.git._coop_pull_if_remote_updated() is None
    assert gitpkg.head_commit(worktree) == head
    assert gitpkg.read_json_at_ref(worktree, "manifest.json", "HEAD")["object_uuid"] == object_uuid

    # As cloned by an older EDSL: a locally generated uuid in the manifest.
    manifest = json.loads((worktree / "manifest.json").read_text())
    manifest["object_uuid"] = str(uuid.uuid4())
    (worktree / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    gitpkg.git(worktree, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-am", "older clone")
    count = _commit_count(worktree)
    coop["last_updated_ts"] = "T2"

    info = survey.git._coop_pull_if_remote_updated()

    # main's path: one commit, which holds the repaired uuid and the time.
    assert len(downloads) == 2 and info["status"] == "ok"
    assert _commit_count(worktree) == count + 1
    assert gitpkg.read_json_at_ref(worktree, "manifest.json", "HEAD")["object_uuid"] == object_uuid
    assert _committed_coop_info(worktree)["last_updated_ts"] == "T2"
    assert _sync_record(worktree) is None and gitpkg.status_lines(worktree) == []


def test_the_recorded_time_still_counts_once_coop_info_is_reformatted(
    tmp_path, coop, git_host, monkeypatch
):
    survey, downloads, _ = _synced_object(tmp_path, coop, git_host, monkeypatch)
    worktree = survey.git.worktree_path
    assert survey.git._coop_pull_if_remote_updated() is None
    assert len(downloads) == 1 and survey.git._read_coop_sync_time() == "T1"

    # Someone reformats the file and commits: same values, other bytes.
    info_file = worktree / "coop_info.json"
    before = info_file.read_bytes()
    values = json.loads(before)
    info_file.write_text(json.dumps(dict(reversed(list(values.items()))), indent=8))
    assert info_file.read_bytes() != before and json.loads(info_file.read_bytes()) == values
    gitpkg.git(worktree, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-am", "reformat")
    head = gitpkg.head_commit(worktree)

    # Coop's time has not moved: nothing is downloaded.
    assert survey.git._coop_pull_if_remote_updated() is None
    assert len(downloads) == 1 and gitpkg.head_commit(worktree) == head
    assert _sync_record(worktree) == {"last_updated_ts": "T1"}


def test_the_recorded_time_still_counts_once_an_unrelated_coop_info_field_changes(
    tmp_path, coop, git_host, monkeypatch
):
    survey, downloads, _ = _synced_object(tmp_path, coop, git_host, monkeypatch)
    worktree = survey.git.worktree_path
    assert survey.git._coop_pull_if_remote_updated() is None
    assert len(downloads) == 1 and survey.git._read_coop_sync_time() == "T1"

    # Someone points the package at another git repo and commits: the Coop
    # object and its tracked time are as they were.
    info_file = worktree / "coop_info.json"
    values = json.loads(info_file.read_bytes())
    assert values["git_remote_url"]
    info_file.write_text(json.dumps({**values, "git_remote_url": "file:///moved.git"}, indent=2, sort_keys=True) + "\n")
    gitpkg.git(worktree, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-am", "move the repo")

    # Coop's time has not moved: the save downloads nothing, so the unsaved
    # edit in memory is the one committed.
    survey.name = "unsaved edit"
    info = survey.git.save(message="my edit")

    assert len(downloads) == 1 and survey.name == "unsaved edit"
    assert info["status"] == "ok"
    assert Survey.git._spec.read(worktree, "HEAD").name == "unsaved edit"

    # The time itself still retires the record.
    info_file.write_text(json.dumps({**values, "last_updated_ts": "T9"}))
    assert _sync_record(worktree) is None and survey.git._read_coop_sync_time() is None


def test_the_recorded_time_still_counts_once_a_null_alias_url_is_removed(
    tmp_path, coop, git_host, monkeypatch
):
    survey, downloads, _ = _synced_object(tmp_path, coop, git_host, monkeypatch)
    worktree = survey.git.worktree_path
    commit = ("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-am")
    # Coop gives "alias_url": null for an object with no alias, and the
    # package's coop_info.json holds it.
    info_file = worktree / "coop_info.json"
    without = json.loads(info_file.read_bytes())
    assert "alias_url" not in without
    info_file.write_text(json.dumps({**without, "alias_url": None}, indent=2, sort_keys=True) + "\n")
    gitpkg.git(worktree, *commit, "as Coop gives it")
    assert survey.git._coop_pull_if_remote_updated() is None
    assert len(downloads) == 1 and survey.git._read_coop_sync_time() == "T1"

    # Someone drops the null field and commits: the binding is as it was.
    info_file.write_text(json.dumps(without, indent=2, sort_keys=True) + "\n")
    gitpkg.git(worktree, *commit, "drop the null alias")

    # Coop's time has not moved: the save downloads nothing, so the unsaved
    # edit in memory is the one committed.
    survey.name = "unsaved edit"
    info = survey.git.save(message="my edit")

    assert len(downloads) == 1 and survey.name == "unsaved edit"
    assert info["status"] == "ok"
    assert Survey.git._spec.read(worktree, "HEAD").name == "unsaved edit"
    assert _sync_record(worktree) == {"last_updated_ts": "T1"}

    # An alias that is given still retires the record.
    info_file.write_text(json.dumps({**without, "alias_url": "https://ep.example/tester/renamed"}))
    assert _sync_record(worktree) is None and survey.git._read_coop_sync_time() is None


def test_the_recorded_time_still_counts_once_the_url_is_spelled_another_way(
    tmp_path, coop, git_host, monkeypatch
):
    survey, downloads, object_uuid = _synced_object(tmp_path, coop, git_host, monkeypatch)
    worktree = survey.git.worktree_path
    commit = ("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-am")
    info_file = worktree / "coop_info.json"

    def write(values):
        info_file.write_text(json.dumps(values, indent=2, sort_keys=True) + "\n")

    url = f"https://ep.example/content/{object_uuid}"
    tracked = {**json.loads(info_file.read_bytes()), "url": url}
    write(tracked)
    gitpkg.git(worktree, *commit, "as Coop gives it")
    assert survey.git._coop_pull_if_remote_updated() is None
    assert len(downloads) == 1 and survey.git._read_coop_sync_time() == "T1"

    # Someone adds a trailing slash to the URL and commits: Coop resolves it
    # to the same object.
    write({**tracked, "url": url + "/"})
    gitpkg.git(worktree, *commit, "a trailing slash")

    # Coop's time has not moved: the save downloads nothing, so the unsaved
    # edit in memory is the one committed.
    survey.name = "unsaved edit"
    info = survey.git.save(message="my edit")

    assert len(downloads) == 1 and survey.name == "unsaved edit"
    assert info["status"] == "ok"
    assert Survey.git._spec.read(worktree, "HEAD").name == "unsaved edit"
    assert _sync_record(worktree) == {"last_updated_ts": "T1"}

    # Other spellings of the same server, and of the object the uuid names.
    for same in (
        f"HTTPS://EP.Example:443/content/{object_uuid}",
        f" https://ep.example/content/{object_uuid}?utm=1 ",
        "https://ep.example/content/tester/an-alias",
    ):
        write({**tracked, "url": same})
        assert survey.git._read_coop_sync_time() == "T1", same
        write({**tracked, "alias_url": same})
        recorded = survey.git._coop_info_sha256()
        write({**tracked, "alias_url": same.strip().replace("an-alias", "renamed")})
        assert survey.git._coop_info_sha256() == recorded, same

    # A URL on a different server still retires the record.
    for other in (
        f"https://other.example/content/{object_uuid}",
        f"http://ep.example/content/{object_uuid}",
        f"https://ep.example:8443/content/{object_uuid}",
        f"ep.example/content/{object_uuid}",
    ):
        write({**tracked, "url": other})
        assert _sync_record(worktree) is None and survey.git._read_coop_sync_time() is None, other

    # With no uuid the object is fetched by the URL's path, which then counts
    # (but for a trailing slash); with no url either, by the alias's.
    def sha(**values):
        write({"last_updated_ts": "T1", **values})
        return survey.git._coop_info_sha256()

    alias = "https://ep.example/content/tester/an-alias"
    assert sha(url=url) == sha(url=url + "/") == sha(url=url, uuid=None) == sha(url=url, uuid="")
    assert sha(url=url) != sha(url=url.replace(object_uuid, str(uuid.uuid4())))
    assert sha(url=url, alias_url=alias) == sha(url=url, alias_url=alias + "-renamed")
    assert sha(alias_url=alias) == sha(alias_url=alias + "/") == sha(alias_url=alias, url=None)
    assert sha(alias_url=alias) != sha(alias_url=alias + "-renamed")

    # A file that is not a JSON object counts for its bytes.
    info_file.write_text("[1]")
    assert survey.git._coop_info_sha256() == hashlib.sha256(b"[1]").hexdigest()


def test_the_recorded_time_still_counts_once_a_second_url_on_the_same_server_is_removed(
    tmp_path, coop, git_host, monkeypatch
):
    survey, downloads, object_uuid = _synced_object(tmp_path, coop, git_host, monkeypatch)
    worktree = survey.git.worktree_path
    commit = ("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-am")
    info_file = worktree / "coop_info.json"

    def write(values):
        info_file.write_text(json.dumps(values, indent=2, sort_keys=True) + "\n")

    url = f"https://ep.example/content/{object_uuid}"
    alias = "https://ep.example/content/tester/an-alias"
    tracked = {**json.loads(info_file.read_bytes()), "url": url, "alias_url": alias}
    assert tracked["uuid"] == object_uuid
    write(tracked)
    gitpkg.git(worktree, *commit, "as Coop gives it, with an alias")
    assert survey.git._coop_pull_if_remote_updated() is None
    assert len(downloads) == 1 and survey.git._read_coop_sync_time() == "T1"

    # Someone removes the alias URL and commits: the uuid still names the
    # object and ``url`` still names the server.
    without_alias = {key: value for key, value in tracked.items() if key != "alias_url"}
    write(without_alias)
    gitpkg.git(worktree, *commit, "no alias")

    # Coop's time has not moved: the save downloads nothing, so the unsaved
    # edit in memory is the one committed.
    survey.name = "unsaved edit"
    info = survey.git.save(message="my edit")

    assert len(downloads) == 1 and survey.name == "unsaved edit"
    assert info["status"] == "ok"
    assert Survey.git._spec.read(worktree, "HEAD").name == "unsaved edit"
    assert _sync_record(worktree) == {"last_updated_ts": "T1"}

    # The servers are a set: which key names one, and how often, is nothing.
    def sha(values):
        write(values)
        return survey.git._coop_info_sha256()

    recorded = sha(without_alias)
    assert sha(tracked) == recorded
    assert sha({**without_alias, "url": None, "alias_url": alias}) == recorded
    elsewhere = "https://other.example/content/tester/an-alias"
    assert sha({**tracked, "alias_url": elsewhere}) == sha(
        {**tracked, "url": elsewhere, "alias_url": url}
    )

    # A URL on a new server, or the last URL of a server going away, still
    # retires the record.
    for other in (
        {**tracked, "alias_url": elsewhere},
        {**without_alias, "url": elsewhere},
        {**without_alias, "url": None},
    ):
        write(other)
        assert _sync_record(worktree) is None and survey.git._read_coop_sync_time() is None, other


def test_sync_restores_an_edsl_version_the_committed_manifest_lacks(
    tmp_path, coop, git_host, monkeypatch
):
    survey, downloads, _ = _synced_object(tmp_path, coop, git_host, monkeypatch)
    worktree = survey.git.worktree_path
    manifest = json.loads((worktree / "manifest.json").read_text())
    assert manifest.pop("edsl_version")
    (worktree / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    gitpkg.git(worktree, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-am", "no version")
    count = _commit_count(worktree)

    info = survey.git._coop_pull_if_remote_updated()

    # main's path: one commit, which holds the field and the time.
    assert len(downloads) == 1 and info["status"] == "ok"
    assert _commit_count(worktree) == count + 1
    assert gitpkg.read_json_at_ref(worktree, "manifest.json", "HEAD")["edsl_version"]
    assert _committed_coop_info(worktree)["last_updated_ts"] == "T1"
    assert _sync_record(worktree) is None and gitpkg.status_lines(worktree) == []


def test_sync_removes_an_untracked_file_that_the_users_git_status_hides(
    tmp_path, coop, git_host, monkeypatch
):
    survey, downloads, _ = _synced_object(tmp_path, coop, git_host, monkeypatch)
    worktree = survey.git.worktree_path
    _global_git_config(tmp_path, monkeypatch, "[status]\n\tshowUntrackedFiles = no\n")
    extra = worktree / "questions" / "backup.json"
    extra.write_bytes((worktree / "questions" / "000001.json").read_bytes())
    assert gitpkg.status_lines(worktree) == []  # the user's git status calls it clean
    count = _commit_count(worktree)

    info = survey.git._coop_pull_if_remote_updated()

    # main's path, though Coop's object is the committed one: the writer
    # removes the file, and the time is in coop_info.json.
    assert len(downloads) == 1 and info["status"] == "ok"
    assert not extra.exists()
    assert _commit_count(worktree) == count + 1
    assert _committed_coop_info(worktree)["last_updated_ts"] == "T1"
    assert _sync_record(worktree) is None


def test_sync_removes_an_extra_question_file_that_git_ignores(
    tmp_path, coop, git_host, monkeypatch
):
    survey, downloads, _ = _synced_object(tmp_path, coop, git_host, monkeypatch)
    worktree = survey.git.worktree_path
    # An ordinary unpacked package holds no ignored file.
    assert gitpkg.status_lines(worktree, untracked_all=True, ignored=True) == []
    exclude = worktree / ".git" / "info" / "exclude"
    exclude.parent.mkdir(parents=True, exist_ok=True)
    exclude.write_text("questions/backup.json\n")
    extra = worktree / "questions" / "backup.json"
    extra.write_bytes((worktree / "questions" / "000001.json").read_bytes())
    assert gitpkg.status_lines(worktree, untracked_all=True) == []  # ignored, not untracked
    count = _commit_count(worktree)

    info = survey.git._coop_pull_if_remote_updated()

    # main's path, though Coop's object is the committed one: the writer
    # removes the file, which validate would call an extra question file.
    assert len(downloads) == 1 and info is not None
    assert not extra.exists()
    assert _commit_count(worktree) == count + 1
    assert _committed_coop_info(worktree)["last_updated_ts"] == "T1"
    assert _sync_record(worktree) is None
    Survey.git.open(tmp_path / "survey.ep").validate()


def test_sync_commits_when_the_checkout_is_dirty_so_the_next_save_works(
    tmp_path, coop, git_host, monkeypatch
):
    package_path, _, _ = _pushed_package(tmp_path, coop, git_host)
    survey = Survey.git.load(package_path, sync_coop=False)
    worktree = survey.git.worktree_path
    # A file committed as executable. Unzipping the .ep drops the bit, so the
    # reopened checkout is dirty before anything is done to it.
    gitpkg.git(worktree, "config", "core.filemode", "true")
    (worktree / "manifest.json").chmod(0o755)
    gitpkg.git(worktree, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-am", "executable")
    assert gitpkg.git(worktree, "ls-tree", "HEAD", "manifest.json", capture=True).startswith("100755")
    survey.git._pack_archive()
    survey = Survey.git.load(package_path, sync_coop=False)
    worktree = survey.git.worktree_path
    assert gitpkg.status_lines(worktree) == ["M manifest.json"]
    head = gitpkg.head_commit(worktree)
    downloads = _coop_serves(monkeypatch, coop, Survey, Survey.example(), "T1")

    info = survey.git._coop_pull_if_remote_updated()

    # main's path, though Coop's object is the committed one: its commit
    # leaves the checkout clean, and the time is in coop_info.json.
    assert len(downloads) == 1 and info["status"] == "ok"
    assert gitpkg.head_commit(worktree) != head and gitpkg.status_lines(worktree) == []
    assert _committed_coop_info(worktree)["last_updated_ts"] == "T1"
    assert _sync_record(worktree) is None
    survey.name = "edited after the sync"
    assert survey.git.save(message="my edit", sync_coop=False)["status"] == "ok"


@pytest.mark.parametrize("flag", ["--assume-unchanged", "--skip-worktree"])
def test_sync_commits_when_a_file_the_index_hides_differs_from_head(
    tmp_path, coop, git_host, monkeypatch, flag
):
    package_path, _, _ = _pushed_package(tmp_path, coop, git_host)
    survey = Survey.git.load(package_path, sync_coop=False)
    worktree = survey.git.worktree_path
    # The index that travels in the .ep tells git not to look at a question,
    # and the question's file is not the committed one.
    name = "questions/000001.json"
    committed = (worktree / name).read_bytes()
    gitpkg.git(worktree, "update-index", flag, name)
    question = json.loads(committed)
    question["question_text"] = "New question wording"
    (worktree / name).write_text(json.dumps(question), encoding="utf-8")
    survey.git._pack_archive()
    code, out = _ep("validate", "--file", package_path)
    assert code == 5 and out["error"]["code"] == "PACKAGE_CONTENT_MISMATCH", out
    survey = Survey.git.load(package_path, sync_coop=False)
    worktree = survey.git.worktree_path
    assert gitpkg.status_lines(worktree) == []  # git status calls it clean
    assert gitpkg.archived_content_changes(worktree, survey.git.commit) == [name]
    head = gitpkg.head_commit(worktree)
    committed_object = Survey.git._spec.read(worktree, "HEAD")
    downloads = _coop_serves(monkeypatch, coop, Survey, committed_object, "T1")

    info = survey.git._coop_pull_if_remote_updated()

    # main's path, though Coop's object is the committed one: it writes Coop's
    # object over the altered file, and the time is in coop_info.json.
    assert len(downloads) == 1 and info["status"] == "ok"
    assert gitpkg.head_commit(worktree) != head
    assert _committed_coop_info(worktree)["last_updated_ts"] == "T1"
    assert _sync_record(worktree) is None
    assert gitpkg.archived_content_changes(worktree, gitpkg.head_commit(worktree)) == []
    code, out = _ep("validate", "--file", package_path)
    assert code == 0 and out["status"] == "ok", out


def test_the_recorded_time_does_not_count_once_git_replaces_coop_info(
    tmp_path, coop, monkeypatch
):
    survey = Survey.example()
    _bound_to_coop(
        survey, tmp_path / "survey.ep", {"uuid": "u-1", "owner_username": "tester"}
    )
    worktree = survey.git.worktree_path
    downloads = _coop_serves(monkeypatch, coop, Survey, Survey.example(), "T1")
    assert survey.git._coop_pull_if_remote_updated() is None
    assert survey.git._coop_pull_if_remote_updated() is None
    assert len(downloads) == 1 and _sync_record(worktree) == {"last_updated_ts": "T1"}

    # Plain git brings another coop_info.json, as a fast-forward from another
    # copy's push would: EDSL's writer is not involved.
    info = json.loads((worktree / "coop_info.json").read_text())
    (worktree / "coop_info.json").write_text(
        json.dumps({**info, "last_updated_ts": "T0", "description": "another copy's"})
    )
    gitpkg.git(worktree, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-am", "another copy's push")
    head = gitpkg.head_commit(worktree)
    assert (worktree / SYNC_FILE).exists() and _sync_record(worktree) is None
    # Coop's time equals the old record, and its object is not the package's.
    on_coop = Survey.example()
    on_coop.name = "changed on coop"
    downloads = _coop_serves(monkeypatch, coop, Survey, on_coop, "T1")

    info = survey.git._coop_pull_if_remote_updated()

    assert len(downloads) == 1 and info is not None
    assert gitpkg.head_commit(worktree) != head
    assert _committed_coop_info(worktree)["last_updated_ts"] == "T1"
    assert Survey.git.load(tmp_path / "survey.ep", sync_coop=False) == on_coop


def _pydantic_survey(model, name=None):
    from edsl.questions import QuestionPydantic

    survey = Survey(
        [QuestionPydantic(question_name="person", question_text="Who?", pydantic_model=model)]
    )
    if name:
        survey.name = name
    return survey


def _pydantic_schema(survey) -> dict:
    return survey.to_dict()["questions"][0]["pydantic_model_schema"]


def test_pulls_add_no_commit_for_a_question_that_reading_head_would_rewrite(
    tmp_path, coop, git_host, monkeypatch
):
    from pydantic import BaseModel

    class Person(BaseModel):
        name: str  # declared before age: the committed "required" is not alphabetical
        age: int

    package_path = tmp_path / "survey.ep"
    _pydantic_survey(Person).git.save(package_path)
    assert _ep("push", package_path)[0] == 0
    repo = _repo(git_host, coop["push"][-1])
    editor_path = tmp_path / "editor.ep"
    assert _ep("clone", f"file://{repo}", "--path", editor_path)[0] == 0

    for n in (1, 2, 3):
        edited = _pydantic_survey(Person, name=f"edit {n}")
        edited.git.save(editor_path, message=f"Editor save {n}", sync_coop=False)
        edited.git.push(remote=gitpkg.REMOTE_NAME)
        downloads = _coop_serves(monkeypatch, coop, Survey, edited, f"T{n}")

        code, out = _ep("pull", package_path)

        assert code == 0, out
        worktree = _unpacked(package_path)
        assert out["data"]["result"] is None and len(downloads) == 1
        assert gitpkg.head_commit(worktree) == _head(repo)
        question = gitpkg.read_json_at_ref(worktree, "questions/000001.json", "HEAD")
        assert question["pydantic_model_schema"]["required"] == ["name", "age"]
        assert _sync_record(worktree) == {"last_updated_ts": f"T{n}"}


def test_sync_copies_in_a_change_that_reading_head_would_not_show(
    tmp_path, coop, git_host, monkeypatch
):
    from typing import Literal

    from pydantic import BaseModel

    class Restricted(BaseModel):
        choice: Literal["yes", "no"]

    class Answer(BaseModel):
        choice: str

    Answer.__name__ = Restricted.__name__ = "Answer"
    survey = _pydantic_survey(Restricted)
    assert _pydantic_schema(survey)["properties"]["choice"]["enum"] == ["yes", "no"]
    survey.git.save(tmp_path / "survey.ep")
    survey.git.coop_push()
    head = survey.git.commit
    # A collaborator lifts the restriction on Coop; no git commit carries it.
    _coop_serves(monkeypatch, coop, Survey, _pydantic_survey(Answer), "T1")

    survey.git.coop_push()  # syncs with Coop first, then sends the object

    worktree = survey.git.worktree_path
    assert gitpkg.git(worktree, "log", "--format=%s", f"{head}..HEAD", capture=True).splitlines()[-1] == "Coop sync Survey"
    assert _sync_record(worktree) is None
    committed = gitpkg.read_json_at_ref(worktree, "questions/000001.json", "HEAD")
    assert "enum" not in committed["pydantic_model_schema"]["properties"]["choice"]
    sent = coop["patch"][-1]["value"]
    assert "enum" not in _pydantic_schema(sent)["properties"]["choice"]


def _git_state(worktree: Path):
    """What a comparison must leave alone: status, HEAD, refs and the index."""
    status = gitpkg.status_lines(worktree)  # also settles the index after an unpack
    return (
        status,
        gitpkg.head_commit(worktree),
        gitpkg.git(worktree, "for-each-ref", capture=True),
        (worktree / ".git" / "index").read_bytes(),
        sorted(p.name for p in (worktree / ".git").iterdir()),
    )


def _global_git_config(tmp_path, monkeypatch, text):
    (tmp_path / "global-gitconfig").write_text(text)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "global-gitconfig"))


def test_sync_adds_no_commit_where_git_converts_line_endings(
    tmp_path, coop, git_host, monkeypatch
):
    # As on Windows: git stores LF, the writer makes CRLF, and git add turns
    # it back into LF, so a commit would hold only the time.
    from edsl.surveys import survey_git

    package_path, _, _ = _pushed_package(tmp_path, coop, git_host)
    write = survey_git._write_survey

    def write_crlf(path, survey, **kwargs):
        info = write(path, survey, **kwargs)
        for file in Path(path).rglob("*.json"):
            if ".git" not in file.parts:
                file.write_bytes(file.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
        return info

    monkeypatch.setattr(survey_git, "_write_survey", write_crlf)
    _global_git_config(tmp_path, monkeypatch, "[core]\n\tautocrlf = true\n")
    survey = Survey.git.load(package_path, sync_coop=False)
    head = survey.git.commit
    changed = Survey.example()
    changed.questions[0].question_text = "Changed on Coop?"
    assert survey.git._committed_object_equals(changed) is False
    _coop_serves(monkeypatch, coop, Survey, Survey.example(), "T1")

    assert survey.git._coop_pull_if_remote_updated() is None

    worktree = survey.git.worktree_path
    assert gitpkg.head_commit(worktree) == head
    assert _sync_record(worktree) == {"last_updated_ts": "T1"}


def test_sync_copies_in_the_removal_of_a_file_marked_export_ignore(
    tmp_path, coop, git_host, monkeypatch
):
    named = Survey.example()
    named.name = "named in the package"
    named.git.save(tmp_path / "survey.ep")
    worktree = named.git.worktree_path
    (worktree / ".gitattributes").write_text("metadata/name.json export-ignore\n")
    (worktree / ".gitignore").write_text("metadata/\n")
    gitpkg.git(worktree, "add", "-f", ".gitattributes", ".gitignore")
    gitpkg.git(worktree, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-m", "attributes")
    named.git.coop_push()
    assert "metadata/name.json" in gitpkg.git(worktree, "ls-files", capture=True)
    assert named.git._committed_object_equals(Survey.from_dict(named.to_dict())) is True
    _coop_serves(monkeypatch, coop, Survey, Survey.example(), "T1")  # name removed

    info = named.git._coop_pull_if_remote_updated()

    assert info is not None and info["status"] == "ok"
    assert "metadata/name.json" not in gitpkg.git(
        worktree, "ls-tree", "-r", "--name-only", "HEAD", capture=True
    )
    assert _sync_record(worktree) is None


def test_the_comparison_never_writes_through_a_committed_symlink(
    tmp_path, coop, monkeypatch
):
    from edsl import AgentList

    agents = AgentList.example()
    _bound_to_coop(agents, tmp_path / "agents.ep", {"uuid": "a-uuid"})
    worktree = agents.git.worktree_path
    outside = tmp_path / "someone-elses-notes.md"
    outside.write_text("not ours\n")
    (worktree / "README.md").unlink()
    (worktree / "README.md").symlink_to(outside)
    gitpkg.git(worktree, "add", "-A")
    gitpkg.git(worktree, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-m", "link")
    assert gitpkg.git(worktree, "ls-tree", "HEAD", "README.md", capture=True).startswith("120000")

    assert agents.git._committed_object_equals(AgentList.example()) is False

    assert outside.read_text() == "not ours\n"


def test_a_type_whose_writer_runs_git_is_never_written_to_a_scratch_folder(
    tmp_path, coop, monkeypatch
):
    import tempfile

    from edsl.research_agent_sessions.session import ResearchAgentSession

    session = ResearchAgentSession.example()
    head = _bound_to_coop(session, tmp_path / "session.ep", {"uuid": "s-uuid"})
    outer = tmp_path / "someones-checkout"
    (outer / "tmp").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(outer)], check=True)
    monkeypatch.setattr(tempfile, "tempdir", str(outer / "tmp"))  # TMPDIR in a repo
    _coop_serves(monkeypatch, coop, ResearchAgentSession, session, "T1")

    assert session.git._committed_object_equals(session) is False
    info = session.git._coop_pull_if_remote_updated()

    # main's behaviour, and nothing staged in the enclosing repository
    assert info is not None and gitpkg.head_commit(session.git.worktree_path) != head
    assert gitpkg.git(outer, "status", "--porcelain", capture=True) == ""
    assert not (outer / ".git" / "index").exists()


def test_the_comparison_leaves_the_package_and_its_surroundings_alone(
    tmp_path, coop, git_host, monkeypatch
):
    import tempfile

    from edsl.surveys import survey_git

    package_path, _, _ = _pushed_package(tmp_path, coop, git_host)
    outer = tmp_path / "someones-checkout"
    (outer / "tmp").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(outer)], check=True)
    monkeypatch.setattr(tempfile, "tempdir", str(outer / "tmp"))
    survey = Survey.git.load(package_path, sync_coop=False)
    worktree = survey.git.worktree_path
    before = _git_state(worktree)
    changed = Survey.example()
    changed.questions[0].question_text = "Changed on Coop?"

    assert survey.git._committed_object_equals(Survey.example()) is True
    assert _git_state(worktree) == before
    assert survey.git._committed_object_equals(changed) is False
    assert _git_state(worktree) == before

    write = survey_git._write_survey

    def write_then_fail(path, survey, **kwargs):
        write(path, survey, **kwargs)
        raise RuntimeError("stopped midway")

    monkeypatch.setattr(survey_git, "_write_survey", write_then_fail)
    failing = Survey.git.load(package_path, sync_coop=False)
    before = _git_state(failing.git.worktree_path)

    assert failing.git._committed_object_equals(Survey.example()) is False

    assert _git_state(failing.git.worktree_path) == before
    # the scratch folders are gone
    assert not [p for p in (outer / "tmp").iterdir() if "coop-compare" in p.name]
    assert not (outer / ".git" / "index").exists()
