"""A survey with a shared git repo gets Coop's changes only through that repo."""

import copy
import http.server
import json
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
import types
import uuid
import warnings
from typing import Literal

import pytest
import requests
from pydantic import create_model

from edsl import (
    QuestionFreeText,
    QuestionLinearScale,
    QuestionNumerical,
    QuestionPydantic,
    Survey,
)
from edsl.base import git_catch_up
from edsl.base import git_package as gitpkg
from edsl.instructions import ChangeInstruction, Instruction
from edsl.jobs import jobs_git
from edsl.surveys import survey_git
from edsl.surveys.exceptions import SurveyError
from tests.test_cli_package_git import (
    FakeResponse,
    _catch_up,
    _ep,
    _head,
    _package_head,
    _repack_with,
    _sync_record,
    _unpacked,
)

pytestmark = pytest.mark.skipif(
    shutil.which("git") is None, reason="package tests require git"
)

REFUSALS = [404, 422, 503, "timeout"]


def _named(name) -> Survey:
    survey = Survey.example()
    survey.name = name
    return survey


class CoopState:
    """One survey on Coop, with its shared repo. ``asked`` records requests."""

    def __init__(self, tmp_path):
        self.host = tmp_path / "host"
        self.server_url = f"file://{self.host}"
        self.survey, self.time, self.details = None, 0, {}
        self.uuid = str(uuid.uuid4())
        self.repo = self.host / "tester" / f"obj-{self.uuid}.git"
        self.route = None  # a status code or "timeout" instead of doing it
        self.asked, self.urls = [], set()
        self.fail_patches = 0
        self.before_patch = self.after_patch = lambda value: None
        self.down = False
        self.api_key = None

    def make_repo(self):
        self.repo.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["git", "init", "-q", "--bare", "-b", "main", str(self.repo)], check=True
        )

    def saves(self, survey):
        """A save that reaches Coop's database only, as in the old Builder."""
        self.survey = json.loads(json.dumps(survey.to_dict()))  # JSON has text keys
        self.time += 1

    def editor_saves(self, name):
        """The editor puts its save in Coop's database and in the repo."""
        self.saves(_named(name))
        assert self.catch_up()["status"] == "committed"

    def catch_up(self):
        return _catch_up(self.repo, Survey.from_dict(self.survey))

    def metadata(self):
        return {
            "uuid": self.uuid, "owner_username": "tester", **self.details,
            "last_updated_ts": f"2026-12-01T10:00:{self.time:02}+00:00",
        }


@pytest.fixture
def coop(monkeypatch, tmp_path):
    state = CoopState(tmp_path)

    class FakeCoop:
        def __init__(self, url=None):
            state.urls.add(url)
            self.api_key = state.api_key

        def get_metadata(self, url_or_uuid):
            if state.down:
                raise requests.ConnectionError("no network")
            state.asked.append("metadata")
            return state.metadata()

        def patch(self, url_or_uuid, value=None, git_repo=False, **details):
            details = {k: v for k, v in details.items() if v is not None}
            state.before_patch(value)
            if state.fail_patches:
                state.fail_patches -= 1
                raise RuntimeError("the upload failed")
            state.asked.append("content" if value is not None else "details")
            if value is not None:
                state.saves(value)
            state.details.update(details)
            state.after_patch(value)
            return {"uuid": state.uuid, "git_remote_url": f"file://{state.repo}"}

        def pull(self, url_or_uuid, expected_object_type=None, raw=False):
            assert raw
            state.asked.append("download")
            return copy.deepcopy(state.survey)

        def _validate_alias(self, alias):
            pass

        def _resolve_server_response(self, response):
            pass

        def _send_server_request(self, uri, method, **kwargs):
            if method == "GET":
                state.asked.append("server")
                return FakeResponse(body={"objects": [], "server_url": state.server_url})
            assert uri == f"api/v0/git-repos/{state.uuid}/catch-up" and not kwargs
            state.asked.append("route")
            if state.route == "timeout":
                raise requests.Timeout("too slow")
            if state.route:
                return FakeResponse(state.route, {"detail": "the reason"})
            return FakeResponse(body=state.catch_up())

    def first_push(self, **kwargs):
        state.saves(self)
        return {
            "uuid": state.uuid, "owner_username": "tester",
            "git_remote_url": f"file://{state.repo}",
        }

    def download(cls, url_or_uuid, expected_parrot_url=None):
        state.asked.append("download")
        state.urls.add(expected_parrot_url)
        return Survey.from_dict(copy.deepcopy(state.survey))

    import edsl.coop as coop_module

    monkeypatch.setattr(Survey, "push", first_push)
    monkeypatch.setattr(Survey, "pull", classmethod(download))
    monkeypatch.setattr(coop_module, "Coop", FakeCoop)
    return state


@pytest.fixture
def package(tmp_path, coop):
    """A pushed survey, in step with Coop and its repo."""
    path = tmp_path / "survey.ep"
    coop.make_repo()
    _named("first").git.save(path)
    code, out = _ep("push", path)
    assert code == 0, out
    coop.asked.clear()
    return path


def _clone(coop, path):
    code, out = _ep("clone", f"file://{coop.repo}", "--path", path)
    assert code == 0, out
    coop.asked.clear()
    return path


def _read(path) -> Survey:
    return Survey.git.load(path, sync_coop=False)


def _name(path):
    return _read(path).name


def _repo_name(coop):
    return gitpkg.read_json_at_ref(coop.repo, "metadata/name.json", "main")


def _commit_edit(path, name):
    survey = _read(path)
    survey.name = name
    survey.git.save(message=name, sync_coop=False)


def _pulls_to_the_repos_head(coop, path, name):
    code, out = _ep("pull", path)
    assert code == 0, out
    assert _package_head(path) == _head(coop.repo)
    assert _name(path) == name


# --- Fails before this change: pulls that could no longer fast-forward -------


@pytest.mark.parametrize("saved_by", ["editor", "builder"])
def test_opening_an_older_copy_updates_it_and_leaves_it_able_to_pull(package, coop, saved_by):
    if saved_by == "editor":
        coop.editor_saves("edit 1")
    else:
        coop.saves(_named("edit 1"))

    with warnings.catch_warnings():
        warnings.simplefilter("error")
        survey = Survey.git.load(package)
        assert survey.name == _name(package) == "edit 1"
        assert survey.git.commit == _package_head(package) == _head(coop.repo)
        content = package.read_bytes()
        coop.asked.clear()
        assert Survey.git.load(package).name == "edit 1"
    assert coop.asked == ["metadata"] and package.read_bytes() == content

    coop.editor_saves("edit 2")
    _pulls_to_the_repos_head(coop, package, "edit 2")


def test_a_builder_edit_then_an_editor_save_can_both_be_pulled(package, coop):
    coop.saves(_named("builder"))
    _pulls_to_the_repos_head(coop, package, "builder")
    coop.editor_saves("editor")
    _pulls_to_the_repos_head(coop, package, "editor")


def test_a_repo_the_editor_made_can_be_pulled_after_every_save(package, coop, tmp_path):
    maker = _read(_clone(coop, tmp_path / "maker.ep"))
    info = maker.git._read_coop_info()
    maker.git._write_coop_info_and_commit(
        {key: info[key] for key in ("uuid", "git_remote_url")}, message="minimal"
    )
    maker.git.push(remote="origin")
    coop.details = {"alias": "tea", "description": "d", "visibility": "private"}
    copy_path = _clone(coop, tmp_path / "copy.ep")

    for name in ("edit 1", "edit 2"):
        coop.editor_saves(name)
        _pulls_to_the_repos_head(coop, copy_path, name)


def test_the_route_between_the_two_steps_of_a_push_loses_nothing(package, coop, tmp_path):
    other = _clone(coop, tmp_path / "other.ep")
    _commit_edit(package, "mine")
    git_first = []

    def before(value):
        if _repo_name(coop) == "mine":
            git_first.append(coop.catch_up()["status"])

    def after(value):
        if not git_first:
            coop.catch_up()

    coop.before_patch, coop.after_patch = before, after
    code, out = _ep("push", package)

    assert code == 0, out
    assert git_first == ["committed"]
    _pulls_to_the_repos_head(coop, package, "mine")
    _pulls_to_the_repos_head(coop, other, "mine")
    assert _repo_name(coop) == "mine"


def test_save_commits_the_edit_in_memory_when_coop_moved(package, coop):
    survey = _read(package)
    survey.name = "my edit"
    coop.saves(_named("builder"))

    survey.git.save(message="mine")

    assert survey.name == _name(package) == "my edit"
    assert coop.asked == []  # no network


def test_a_push_stops_when_coop_moved_and_brings_its_version_to_the_repo(package, coop):
    _commit_edit(package, "mine")
    head = _package_head(package)
    coop.saves(_named("builder"))

    code, out = _ep("push", package)

    assert code != 0 and out["error"]["code"] == "PUSH_STOPPED"
    assert "work on both sides" in out["error"]["message"]
    assert "content" not in coop.asked and coop.survey["name"] == "builder"
    assert _name(package) == "mine" and _package_head(package) == head
    assert _repo_name(coop) == "builder"


# --- Pushing -----------------------------------------------------------------


@pytest.mark.parametrize("options", [[], ["--description", "it's new"]])
def test_a_push_whose_coop_step_failed_can_be_run_again(package, coop, options):
    _commit_edit(package, "mine")
    coop.fail_patches = 1

    code, out = _ep("push", package, *options)

    assert code != 0 and out["error"]["code"] == "COOP_PUSH_ERROR"
    assert "the survey itself" in out["error"]["message"]
    assert ("--description" in out["error"]["message"]) == bool(options)
    assert _repo_name(coop) == "mine" and coop.survey["name"] == "first"
    assert coop.details == {}

    code, out = _ep("push", package, *options)

    assert code == 0, out
    assert coop.survey["name"] == "mine"
    # not before the Coop step, only to confirm afterwards
    assert "route" not in coop.asked[: coop.asked.index("content")]
    assert coop.details == ({"description": "it's new"} if options else {})
    assert out["data"]["coop_info"]["last_updated_ts"] == coop.metadata()["last_updated_ts"]
    assert out["data"]["commit"] == _package_head(package) == _head(coop.repo)


def test_a_push_whose_details_failed_names_them_and_can_be_run_again(package, coop):
    def fail_the_details(value):
        coop.fail_patches = 1

    coop.after_patch = fail_the_details
    code, out = _ep("push", package, "--alias", "tea")
    assert code != 0
    assert "Still to do on Coop: --alias." in out["error"]["message"]

    coop.after_patch, coop.fail_patches = lambda value: None, 0
    code, out = _ep("push", package, "--alias", "tea")
    assert code == 0, out
    assert coop.details == {"alias": "tea"} and out["data"]["coop_info"]["alias"] == "tea"


@pytest.mark.parametrize("refusal", REFUSALS)
def test_a_push_sends_nothing_unless_git_surely_has_coops_version(package, coop, refusal):
    _commit_edit(package, "mine")
    head = _head(coop.repo)
    coop.saves(_named("builder"))
    coop.route = refusal

    code, out = _ep("push", package)

    assert code != 0 and out["error"]["code"] == "PUSH_STOPPED"
    assert "nothing was sent" in out["error"]["message"]
    if refusal == 422:
        assert "the reason" in out["error"]["message"]
    assert _head(coop.repo) == head
    assert "content" not in coop.asked and coop.survey["name"] == "builder"
    assert _name(package) == "mine"


def test_a_survey_the_route_refuses_can_be_pushed_again_and_again(package, coop):
    coop.route = 422
    for name in ("one", "two"):
        _commit_edit(package, name)
        code, out = _ep("push", package)
        assert code == 0, out
        assert coop.survey["name"] == _repo_name(coop) == name
    assert "route" in coop.asked


def test_a_push_adds_no_commit_and_the_next_open_gives_no_warning(package, coop):
    _commit_edit(package, "mine")
    head = _package_head(package)

    code, out = _ep("push", package, "--description", "new")

    assert code == 0, out
    assert _package_head(package) == head == _head(coop.repo)
    assert out["data"]["remote_url"] == f"file://{coop.repo}"
    assert _sync_record(package) == {"last_updated_ts": coop.metadata()["last_updated_ts"]}
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        Survey.git.load(package)
    coop.editor_saves("theirs")
    assert Survey.git.load(package).name == "theirs"


@pytest.mark.parametrize("name, in_git", [("theirs", True), ("first", False)])
def test_a_push_records_no_time_when_something_landed_on_top(package, coop, name, in_git):
    """Somebody else's save, or, once Coop was patched, an old survey in git."""
    _commit_edit(package, "mine")
    if in_git:
        coop.after_patch = lambda value: coop.editor_saves(name)
    else:
        coop.before_patch = lambda value: coop.catch_up()

    code, out = _ep("push", package)

    assert code == 0, out
    assert _sync_record(package) is None and _name(package) == "mine"
    newest = "theirs" if in_git else "mine"
    assert Survey.git.load(package).name == newest
    _pulls_to_the_repos_head(coop, package, newest)


@pytest.mark.parametrize("problem", ["Coop", "git"])
def test_a_push_is_done_when_it_cannot_be_confirmed(package, coop, problem):
    coop.details = {"alias": "old", "description": "d"}
    _commit_edit(package, "mine")

    def go_down(value):
        if problem == "Coop":
            coop.down = True
        elif value is None:  # after the last step
            coop.repo.rename(coop.repo.with_suffix(".away"))

    coop.after_patch = go_down
    code, out = _ep("push", package, "--alias", "tea", "--description", "new")

    assert code == 0, out
    info = out["data"]["coop_info"]
    assert (info["alias"], info["description"]) == ("tea", "new")
    assert _sync_record(package) is None


def test_git_and_coop_get_the_survey_as_it_was_when_the_push_began(package, coop):
    survey = _read(package)
    survey.name = "mine"
    server, original = [], coop.metadata

    def edited_meanwhile():
        survey.name = "later"
        if not server:  # another object commits in the same checkout
            server.append(True)
            other = survey.git._load_from_worktree()
            other.name = "other"
            other.git._remember()
            other.git.save()
        return original()

    coop.metadata = edited_meanwhile
    result = survey.git.coop_push()

    assert result["commit"] == _head(coop.repo)
    assert _repo_name(coop) == coop.survey["name"] == "mine"
    assert survey.name == "later" and _name(package) == "other"


def test_a_push_tells_a_copy_without_own_work_to_pull(package, coop):
    coop.editor_saves("edit")

    code, out = _ep("push", package)

    assert code != 0 and "ep pull" in out["error"]["message"]
    assert "content" not in coop.asked and _name(package) == "first"
    _pulls_to_the_repos_head(coop, package, "edit")
    assert _ep("push", package)[0] == 0


def test_a_push_git_refuses_leaves_coop_alone(package, coop, tmp_path):
    other = _read(_clone(coop, tmp_path / "other.ep"))
    other.name = "theirs"
    other.git.save(sync_coop=False)
    other.git.push(remote="origin")  # Coop's time has not moved
    _commit_edit(package, "mine")

    code, out = _ep("push", package)

    assert code != 0 and "work on both sides" in out["error"]["message"]
    assert "content" not in coop.asked and _name(package) == "mine"
    assert _repo_name(coop) == "theirs"


def test_a_push_uses_one_coop_server_throughout(package, coop):
    survey = _read(package)
    survey.name = "mine"
    coop.saves(_named("first"))
    coop.route = 422  # so the comparison downloads too
    coop.urls.clear()

    survey.git.coop_push(expected_parrot_url="https://staging.example.invalid")

    assert "download" in coop.asked
    assert coop.urls == {"https://staging.example.invalid"}


def _colours(*allowed) -> Survey:
    model = create_model("Colour", colour=(Literal[allowed], ...))
    return Survey([QuestionPydantic("colour", "Which colour?", pydantic_model=model)])


def _with_a_change_instruction() -> Survey:
    return Survey([
        Instruction(name="brief", text="Be brief."), QuestionFreeText("a", "A?"),
        ChangeInstruction(drop=["brief"]), QuestionFreeText("b", "B?"),
    ])


def _with_option_labels() -> Survey:
    # As numbers these keys sort 2, 10; as text, 10, 2.
    labels = {0: "Never", 2: "Rarely", 10: "Always"}
    return Survey([QuestionLinearScale("often", "How often?", list(range(11)), labels)])


@pytest.mark.parametrize(
    "make",
    [lambda: _colours("red", "blue"), _with_a_change_instruction, _with_option_labels],
    ids=["allowed values", "change instruction", "option labels"],
)
@pytest.mark.parametrize("read_from_file", [False, True])
def test_a_survey_can_be_pushed_again_and_again_without_the_route(
    tmp_path, coop, make, read_from_file
):
    coop.make_repo()
    path = tmp_path / "survey.ep"
    survey = make()
    survey.git.save(path)
    survey.git.coop_push()
    coop.route = 422
    for name in ("one", "two", "three"):
        if read_from_file:
            survey = _read(path)
        survey.name = name
        survey.git.coop_push()
        assert coop.survey["name"] == _repo_name(coop) == name
    assert coop.asked.count("route") == coop.asked.count("download") == 3


@pytest.mark.parametrize("read_from_file", [False, True])
def test_a_change_of_only_the_allowed_values_is_not_missed(tmp_path, coop, read_from_file):
    coop.make_repo()
    path = tmp_path / "survey.ep"
    survey = _colours("red", "blue")
    survey.git.save(path)
    survey.git.coop_push()
    if read_from_file:  # the question read from the file allows any text
        survey = _read(path)
        survey.git.coop_push()
    head = _head(coop.repo)
    coop.saves(_colours("red", "green"))
    coop.route = 422
    coop.asked.clear()

    with pytest.raises(git_catch_up.CatchUpError, match="nothing was sent"):
        survey.git.coop_push()

    assert "content" not in coop.asked and _head(coop.repo) == head


def test_a_push_that_changes_the_visibility_sends_nothing(package, coop):
    coop.details = {"visibility": "public"}
    _commit_edit(package, "mine")
    coop.saves(_named("builder"))

    code, out = _ep("push", package, "--visibility", "private")

    assert code != 0 and out["error"]["code"] == "PUSH_STOPPED"
    command = f"`ep update-metadata {coop.uuid} --visibility private`"
    assert command in out["error"]["message"]
    assert not {"route", "content", "details"} & set(coop.asked)
    assert _repo_name(coop) == "first"

    coop.saves(_named("first"))
    coop.details = {"visibility": "private"}
    code, out = _ep("push", package, "--visibility", "private")
    assert code == 0, out
    assert coop.survey["name"] == _repo_name(coop) == "mine"


# --- An empty repo: the first push reached Coop, its git step failed ---------


@pytest.fixture
def half_pushed(tmp_path, coop):
    path = tmp_path / "survey.ep"
    _named("first").git.save(path)
    assert _ep("push", path)[1]["error"]["code"] == "GIT_PUSH_ERROR"
    coop.make_repo()
    coop.asked.clear()
    return path


def test_an_empty_repo_gets_the_push_when_coop_has_not_moved(half_pushed, coop):
    code, out = _ep("push", half_pushed)
    assert code == 0, out
    assert _head(coop.repo) == _package_head(half_pushed)
    assert "route" not in coop.asked[: coop.asked.index("content")]


def test_an_empty_repo_when_coop_moved_but_holds_the_same(half_pushed, coop):
    coop.saves(_named("first"))
    code, out = _ep("push", half_pushed)
    assert code == 0, out
    assert _head(coop.repo) == _package_head(half_pushed)
    assert coop.asked[: coop.asked.index("content")].count("route") == 2 and "content" in coop.asked


def test_an_empty_repo_when_coop_has_another_version(half_pushed, coop):
    coop.saves(_named("builder"))

    code, out = _ep("push", half_pushed)

    assert code != 0 and "ep pull" in out["error"]["message"]
    assert "content" not in coop.asked and _name(half_pushed) == "first"
    assert _repo_name(coop) == "builder"
    _pulls_to_the_repos_head(coop, half_pushed, "builder")
    assert _ep("push", half_pushed)[0] == 0


@pytest.mark.parametrize("refusal", REFUSALS)
def test_an_empty_repo_gets_nothing_unless_the_route_says_it_is_empty(
    half_pushed, coop, refusal
):
    coop.saves(_named("builder"))
    coop.route = refusal

    code, out = _ep("push", half_pushed)

    assert code != 0 and out["error"]["code"] == "PUSH_STOPPED"
    assert "nothing was sent." in out["error"]["message"]
    assert "content" not in coop.asked and not gitpkg.has_commits(coop.repo)


def test_a_repo_that_cannot_be_reached_is_not_an_empty_one(package, coop):
    _commit_edit(package, "mine")
    coop.saves(_named("builder"))
    coop.repo.rename(coop.repo.with_suffix(".away"))

    coop.route = 503
    code, out = _ep("push", package)

    assert code != 0 and "could not be read" in out["error"]["message"]
    assert "content" not in coop.asked


# --- Opening and pulling -----------------------------------------------------


@pytest.mark.parametrize("refusal", REFUSALS)
def test_without_the_route_a_pull_gets_what_git_has_and_a_warning(package, coop, refusal):
    coop.editor_saves("in git")
    coop.saves(_named("only on Coop"))
    coop.route = refusal

    with pytest.warns(UserWarning, match="Coop may have a newer version"):
        assert _ep("pull", package)[0] == 0

    assert _name(package) == "in git"
    assert _package_head(package) == _head(coop.repo)
    assert _sync_record(package) is None


def test_no_warning_when_git_has_coops_survey_without_the_route(package, coop):
    coop.editor_saves("in git")
    coop.route = 404
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert _ep("pull", package)[0] == _ep("pull", package)[0] == 0
    assert coop.asked.count("route") == 1
    assert _package_head(package) == _head(coop.repo)
    assert _sync_record(package) == {"last_updated_ts": coop.metadata()["last_updated_ts"]}


def test_a_pull_leaves_a_copy_with_own_work_alone(package, coop):
    _commit_edit(package, "mine")
    head = _package_head(package)
    coop.saves(_named("builder"))

    with pytest.warns(UserWarning, match="changes of its own.*ep push"):
        assert _ep("pull", package)[0] == 0

    assert "route" not in coop.asked and "download" not in coop.asked
    assert _package_head(package) == head


def test_a_pull_fails_when_both_sides_have_commits(package, coop):
    _commit_edit(package, "mine")
    coop.editor_saves("theirs")
    code, out = _ep("pull", package)
    message = out["error"]["message"]
    assert code != 0 and "work on both sides" in message
    assert "route" not in coop.asked and _name(package) == "mine"

    # The steps it gives work, and the edit is in the file that was moved aside.
    move, clone, diff, push = re.findall(r"`([^`]+)`", message)
    subprocess.run(move, shell=True, check=True)
    assert _ep(*shlex.split(clone)[1:])[0] == 0
    assert "mine" in json.dumps(_ep(*shlex.split(diff)[1:])[1])
    _commit_edit(package, "mine again")
    assert _ep(*shlex.split(push)[1:])[0] == 0
    assert coop.survey["name"] == _repo_name(coop) == "mine again"


@pytest.mark.parametrize("moved", [False, True])
def test_coop_pull_stops_when_there_are_unsaved_edits(package, coop, moved):
    survey = _read(package)
    survey.name = "not saved"
    content = package.read_bytes()
    if moved:
        coop.editor_saves("theirs")
    with pytest.raises(git_catch_up.CatchUpError, match="Save it, or load the file again"):
        survey.git.coop_pull()
    assert survey.name == "not saved" and package.read_bytes() == content
    assert "route" not in coop.asked


def test_a_pull_does_not_overwrite_an_ignored_file(package, coop, tmp_path):
    def keep_a_file(worktree):
        (worktree / ".gitignore").write_text("notes.txt\n")
        gitpkg.commit_paths(worktree, ".gitignore", message="rules")

    _repack_with(package, keep_a_file)
    assert _ep("push", package)[0] == 0
    other = _read(_clone(coop, tmp_path / "other.ep"))
    (other.git.worktree_path / "notes.txt").write_text("theirs")
    gitpkg.git(other.git.worktree_path, "add", "-f", "notes.txt")
    other.git._commit_package_changes("notes")
    other.git.push(remote="origin")
    _repack_with(package, lambda worktree: (worktree / "notes.txt").write_text("mine"))
    head = _package_head(package)

    code, out = _ep("pull", package)

    assert code != 0 and "notes.txt" in out["error"]["message"]
    assert (_unpacked(package) / "notes.txt").read_text() == "mine"
    assert _package_head(package) == head


def test_coop_pull_goes_through_the_repo(package, coop):
    survey = _read(package)
    coop.saves(_named("builder"))
    survey.git.coop_pull()
    assert survey.name == "builder" and survey.git.commit == _head(coop.repo)
    assert "download" not in coop.asked


@pytest.mark.parametrize("answer", [{}, {"last_updated_ts": None}, {"last_updated_ts": 7}, []])
def test_opening_makes_one_request_whatever_coop_answers(package, coop, answer):
    content = package.read_bytes()
    coop.metadata = lambda: answer
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        assert Survey.git.load(package).name == "first"
    assert set(coop.asked) == {"metadata"} and package.read_bytes() == content


def test_opening_leaves_a_copy_with_own_work_alone(package, coop):
    _commit_edit(package, "mine")
    content = package.read_bytes()
    coop.editor_saves("theirs")
    with pytest.warns(UserWarning, match=f"Run `ep push {package}`"):
        assert Survey.git.load(package).name == "mine"
    assert package.read_bytes() == content and coop.asked == ["metadata"]


@pytest.mark.parametrize("refusal", REFUSALS)
def test_opening_without_the_route_gets_what_git_has_and_a_warning(package, coop, refusal):
    coop.editor_saves("in git")
    coop.saves(_named("only on Coop"))
    coop.route = refusal
    with pytest.warns(UserWarning, match="Coop may have a newer version"):
        survey = Survey.git.load(package)
    assert survey.name == _name(package) == "in git"
    assert _sync_record(package) is None


@pytest.mark.parametrize("problem", ["no repo", "file cannot be written"])
def test_opening_works_when_the_copy_cannot_be_updated(package, coop, monkeypatch, problem):
    content, head = package.read_bytes(), _package_head(package)
    coop.editor_saves("theirs")
    if problem == "no repo":
        coop.repo.rename(coop.repo.with_suffix(".away"))
    else:
        accessor = type(_read(package).git)

        def no_space(self):
            raise OSError("no space left")

        monkeypatch.setattr(accessor, "_pack_archive", no_space)
    with pytest.warns(UserWarning, match="newer version|not brought up to date"):
        survey = Survey.git.load(package)
    assert survey.name == "first" and survey.git.commit == head
    assert _package_head(package) == head
    if problem != "no repo":
        assert package.read_bytes() == content


def test_an_edit_of_a_survey_that_opening_updated_can_be_pushed(package, coop):
    coop.saves(_named("builder"))
    survey = Survey.git.load(package)
    survey.questions[0].question_text = "Another wording?"
    survey.git.coop_push()
    assert coop.survey["name"] == _repo_name(coop) == "builder"
    assert _package_head(package) == _head(coop.repo)
    assert coop.survey["questions"][0]["question_text"] == "Another wording?"


def test_no_network(package, coop):
    coop.down = True
    head = _package_head(package)
    with pytest.warns(UserWarning, match="could not be asked"):
        Survey.git.load(package)
    with pytest.warns(UserWarning, match="could not be asked"):
        assert _ep("pull", package)[0] == 0
    code, out = _ep("push", package)
    assert code != 0 and out["error"]["code"] == "PUSH_STOPPED"
    assert _package_head(package) == head

    survey = Survey.git.load(package, sync_coop=False)
    survey.name = "offline"
    survey.git.save()
    assert _name(package) == "offline"


def test_a_commit_without_coop_info_is_not_moved_to(package, coop, tmp_path):
    other = _read(_clone(coop, tmp_path / "other.ep"))
    (other.git.worktree_path / "coop_info.json").unlink()
    other.git._commit_package_changes("no info")
    gitpkg.git(other.git.worktree_path, "push", "origin", "main")
    head = _package_head(package)

    code, out = _ep("pull", package)

    assert code != 0 and "no Coop info" in out["error"]["message"]
    assert _package_head(package) == head


def _plumbing(repo, *args, stdin=None):
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=T", "-c", "user.email=t@example.invalid", *args],
        input=stdin, text=True, capture_output=True, check=True,
    ).stdout


@pytest.mark.parametrize("mode", ["120000", "160000"])
def test_a_commit_with_more_than_plain_files_is_not_moved_to(package, coop, mode):
    coop.saves(_named("first"))
    kind, entry = "commit", _head(coop.repo)
    if mode == "120000":
        kind = "blob"
        entry = _plumbing(coop.repo, "hash-object", "-w", "--stdin", stdin="/outside").strip()
    line = f"{mode} {kind} {entry}\tnotes\n"
    files = _plumbing(coop.repo, "ls-tree", "main")
    tree = _plumbing(coop.repo, "mktree", stdin=files + line).strip()
    planted = _plumbing(coop.repo, "commit-tree", tree, "-p", "main", "-m", "planted").strip()
    _plumbing(coop.repo, "update-ref", "refs/heads/main", planted)
    # The route makes no commit on top, which could drop the entry.
    coop.catch_up = lambda: {"status": "in_sync", "head_sha": planted}
    head = _package_head(package)

    code, out = _ep("pull", package)
    assert code != 0 and "not a plain file" in out["error"]["message"]

    assert line in _plumbing(coop.repo, "ls-tree", "main")
    assert _package_head(package) == head and _sync_record(package) is None


@pytest.mark.parametrize("route", [None, 404])
def test_after_a_failed_fetch_the_packages_own_origin_main_counts_for_nothing(
    package, coop, monkeypatch, route
):
    head = _package_head(package)
    _commit_edit(package, "planted")
    planted = _package_head(package)

    def plant(worktree):
        gitpkg.git(worktree, "update-ref", git_catch_up.TRACKING_REF, planted)
        gitpkg.git(worktree, "reset", "-q", "--hard", head)

    _repack_with(package, plant)
    coop.saves(_named("planted"))
    coop.route = route
    monkeypatch.setattr(
        CoopState, "catch_up", lambda self: {"status": "in_sync", "head_sha": planted}
    )
    coop.repo.rename(coop.repo.with_suffix(".away"))

    with pytest.warns(UserWarning, match="could not be read"):
        assert _ep("pull", package)[0] == 0

    assert _package_head(package) == head and _name(package) == "first"
    assert _sync_record(package) is None


# --- What a package may not do -----------------------------------------------


@pytest.mark.parametrize("question_id", ["../../outside", "/outside", "a\\b", "", 7])
def test_a_question_id_that_is_not_a_plain_file_name_is_refused(
    package, tmp_path, question_id
):
    worktree = _unpacked(package)
    manifest = gitpkg.read_manifest_file(worktree)
    manifest["question_order"][0] = question_id
    gitpkg.write_manifest_dict(worktree, manifest)
    gitpkg.commit_paths(worktree, ".", message="odd id")
    before = sorted(tmp_path.rglob("*"))

    for use in (
        lambda: survey_git._read_survey(worktree, "HEAD"),
        lambda: survey_git._write_survey(worktree, Survey.example()),
        lambda: jobs_git._read_embedded_survey(worktree),
    ):
        with pytest.raises(SurveyError, match="Invalid question id"):
            use()
    assert any("invalid question id" in e for e in survey_git._validate_package(worktree))

    assert gitpkg.status_lines(worktree) == []
    assert sorted(tmp_path.rglob("*")) == before


def test_no_filter_of_the_machines_git_config_runs(package, coop, monkeypatch, tmp_path):
    ran = tmp_path / "ran"
    config = tmp_path / "gitconfig"
    config.write_text(
        "".join(
            f'[filter "{name}"]\n\trequired = true\n'
            + "".join(f'\t{key} = "touch {ran}; cat"\n' for key in keys)
            for name, keys in {"lfs": ["clean", "smudge", "process"], "x.y": ["clean", "smudge"]}.items()
        )
    )
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    gitpkg._filters_off.cache_clear()

    survey = _read(package)
    attributes = "*.json filter=lfs\nmetadata/*.json filter=x.y\n"
    (survey.git.worktree_path / ".gitattributes").write_text(attributes)
    survey.git._commit_package_changes("attributes")  # add
    survey.git.push(remote="origin")
    fresh = _read(_clone(coop, tmp_path / "copy.ep"))  # clone
    assert fresh.git._coop_object_changes_nothing(_named("first"))  # the comparison
    fresh.git.restore("HEAD~1")
    fresh.git.checkout("HEAD~1")  # checkout
    fresh.git.checkout("main")

    assert not ran.exists()
    gitpkg._filters_off.cache_clear()


def test_replaced_commits_and_grafts_are_not_followed(package):
    head = _package_head(package)
    _commit_edit(package, "planted")
    planted = _package_head(package)

    def plant(worktree):
        gitpkg.git(worktree, "reset", "-q", "--hard", head)
        gitpkg.git(worktree, "replace", head, planted)
        (worktree / ".git" / "info").mkdir(exist_ok=True)
        (worktree / ".git" / "info" / "grafts").write_text(f"{head}\n")

    _repack_with(package, plant)

    survey = _read(package)
    assert survey.name == "first" and gitpkg.status_lines(survey.git.worktree_path) == []
    assert not (survey.git.worktree_path / ".git" / "info" / "grafts").exists()
    assert gitpkg.read_json_at_ref(survey.git.worktree_path, "metadata/name.json", "HEAD") == "first"
    assert not gitpkg.has_staged_changes(survey.git.worktree_path)


# --- Where git goes, and with which key --------------------------------------


@pytest.fixture
def servers():
    """Two web servers: Coop's git host and another. ``seen`` has their requests."""
    seen = {"coop": [], "other": []}
    started, redirect = [], {}

    def start(name):
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                seen[name].append(self.headers.get("Authorization"))
                target = redirect.get(name)
                self.send_response(302 if target else 404)
                if target:
                    self.send_header("Location", target + self.path)
                self.end_headers()

            def log_message(self, *args):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        started.append(server)
        return f"http://127.0.0.1:{server.server_port}"

    yield types.SimpleNamespace(
        coop=start("coop"), other=start("other"), seen=seen, redirect=redirect
    )
    for server in started:
        server.shutdown()
        server.server_close()


def _set_origin(package, url, upstream=None):
    def change(worktree):
        gitpkg.git(worktree, "remote", "set-url", "origin", url)
        if upstream:
            gitpkg.git(worktree, "remote", "add", "second", upstream)
            gitpkg.git(worktree, "config", "branch.main.remote", "second")
            gitpkg.git(worktree, "config", "remote.origin.fetch", "+refs/heads/x:refs/heads/x")

    _repack_with(package, change)


@pytest.mark.parametrize("redirect", [False, True])
def test_the_key_goes_to_the_checked_address_only(package, coop, servers, redirect):
    coop.api_key, coop.server_url = "the-key", servers.coop
    name = f"tester/obj-{coop.uuid}.git"
    _set_origin(package, f"{servers.coop}/{name}", upstream=f"{servers.other}/{name}")
    if redirect:
        servers.redirect["coop"] = servers.other
    coop.saves(_named("builder"))

    coop.route = 503
    with pytest.warns(UserWarning, match="could not be read"):
        _ep("pull", package)
    _commit_edit(package, "mine")
    assert _ep("push", package)[0] != 0

    assert servers.seen["other"] == []
    assert set(servers.seen["coop"]) == {"Bearer the-key"}


@pytest.mark.parametrize(
    "origin",
    [
        "{other}/tester/obj-{uuid}.git",
        "{coop}/a/b/obj-{uuid}.git",
        "{coop}/../obj-{uuid}.git",
        "{coop}.evil.test/tester/obj-{uuid}.git",
    ],
)
def test_opening_and_saving_never_contact_an_address_the_file_chose(
    package, coop, servers, origin
):
    coop.api_key, coop.server_url = "the-key", servers.coop
    _set_origin(
        package, origin.format(other=servers.other, coop=servers.coop, uuid=coop.uuid)
    )
    coop.saves(_named("builder"))

    with pytest.warns(UserWarning, match="ep pull"):
        survey = Survey.git.load(package)
    survey.name = "mine"
    survey.git.save()

    assert servers.seen == {"coop": [], "other": []}
    assert "route" not in coop.asked


def test_a_push_repoints_an_origin_that_is_not_coops(package, coop, tmp_path):
    _set_origin(package, f"file://{tmp_path}/old/obj-{coop.uuid}.git")
    _commit_edit(package, "mine")

    code, out = _ep("push", package)

    assert code == 0, out
    assert out["data"]["remote_url"] == f"file://{coop.repo}"
    assert coop.survey["name"] == _repo_name(coop) == "mine"


# --- Objects that share a checkout -------------------------------------------


def _stale(package, coop):
    stale = _read(package)
    other = copy.deepcopy(stale)
    coop.editor_saves("theirs")
    other.git.pull(remote="origin")
    return stale


@pytest.mark.parametrize("comment", [False, True])
def test_a_stale_object_without_edits_is_refreshed_by_save(package, coop, comment):
    stale = _stale(package, coop)
    if comment:
        stale.git.comments.add(body="Reviewed")  # moves git.commit, not the content
    stale.git.save()
    assert stale.name == _name(package) == "theirs"


def test_comments_after_a_refresh_belong_to_the_survey(package, coop):
    survey = _read(package)
    coop.saves(_named("builder"))
    survey.git.coop_pull()

    survey.git.comments.add(body="Reviewed")

    assert survey.git.commit == _package_head(package)
    survey.name = "mine"
    survey.git.save()
    assert _name(package) == "mine"


def _questions(*names) -> Survey:
    return Survey([QuestionFreeText(name, f"{name}?") for name in names])


def test_a_survey_that_got_a_newer_version_forgets_the_old_questions(package, coop):
    survey = _read(package)
    survey.question_names, survey.question_name_to_index  # both are cached
    survey.question_names_to_questions()
    coop.saves(_questions("a", "b"))

    survey.git.coop_pull()

    assert survey.question_names == ["a", "b"]
    assert survey.question_name_to_index == {"a": 0, "b": 1}
    assert list(survey.question_names_to_questions()) == ["a", "b"]


def test_a_stale_object_with_edits_is_not_saved(package, coop):
    stale = _stale(package, coop)
    head = _package_head(package)
    stale.name = "mine"  # ``==`` does not see a name

    with pytest.raises(ValueError, match="moved on"):
        stale.git.save()

    assert stale.name == "mine" and _name(package) == "theirs"
    assert _package_head(package) == head
    stale.git.save(package.with_name("mine.ep"))  # as the message says
    assert _name(package.with_name("mine.ep")) == "mine"


def test_own_comments_old_versions_and_new_surveys_can_be_saved(package, coop):
    survey = _read(package)
    first = survey.git.commit
    survey.git.comments.add(body="Reviewed")
    survey.name = "second"
    survey.git.save()
    assert _name(package) == "second"

    old = Survey.git.load(package, ref=first, sync_coop=False)
    old.git.save()
    assert _name(package) == "first"

    survey = _read(package)
    survey.git.restore("HEAD~1")
    survey.git.save()
    assert _name(package) == "second"

    _named("built").git.save(package)
    assert _name(package) == "built"


# --- All or nothing, time limits, transfers ----------------------------------


@pytest.mark.parametrize("action", ["pull", "save"])
def test_a_file_that_cannot_be_written_can_be_tried_again(
    package, coop, monkeypatch, action
):
    survey = _read(package)
    content = package.read_bytes()
    if action == "pull":
        coop.editor_saves("builder")
    else:
        survey.name = "mine"
    run = survey.git.coop_pull if action == "pull" else survey.git.save

    def disk_full(*args, **kwargs):
        raise OSError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(gitpkg, "pack_package_archive", disk_full)
        with pytest.raises(OSError):
            run()

    assert package.read_bytes() == content
    assert survey.name == ("first" if action == "pull" else "mine")
    run()
    assert survey.name == _name(package) == ("builder" if action == "pull" else "mine")


def test_a_save_that_fails_keeps_files_git_was_told_not_to_show(package, coop):
    survey = _read(package)
    worktree = survey.git.worktree_path
    gitpkg.git(worktree, "config", "status.showUntrackedFiles", "no")
    (worktree / "notes.txt").write_text("mine")
    survey.name = object()  # cannot be written

    with pytest.raises(TypeError):
        survey.git.save()

    assert (worktree / "notes.txt").read_text() == "mine"


def test_a_time_that_cannot_be_recorded_stops_a_push(package, coop):
    _repack_with(package, lambda worktree: (worktree / ".git" / "edsl").write_text(""))
    coop.saves(_named("first"))
    head = _head(coop.repo)
    _commit_edit(package, "mine")
    code, out = _ep("push", package)
    assert code != 0 and out["error"]["code"] == "PUSH_STOPPED"
    assert _head(coop.repo) == head and "content" not in coop.asked


def test_git_and_its_children_end_at_the_time_limit(tmp_path):
    command = ["git", "-c", "alias.wait=!sleep 30", "wait"]
    start = time.monotonic()
    with pytest.raises(gitpkg.GitPackageError, match="Stopped after"):
        gitpkg.run_git(command, timeout=0.5)
    assert time.monotonic() - start < 10


def test_requests_share_one_time_limit(monkeypatch):
    from edsl.coop import coop as coop_module

    limits = []

    def request(*args, timeout, **kwargs):
        limits.append(timeout)
        time.sleep(0.05)
        return types.SimpleNamespace(status_code=200)

    monkeypatch.setattr(coop_module.requests, "request", request)
    client = coop_module.Coop(api_key="k", url="http://coop.test")
    with coop_module.request_deadline(5):
        client._send_server_request("a", "GET")
        client._send_server_request("b", "POST")
    client._send_server_request("c", "GET")
    assert 5 >= limits[0] > limits[1] > 4 and limits[2] == 40


@pytest.mark.parametrize("stored", ["signed url", "old format"])
def test_the_raw_json_is_what_coop_stores(monkeypatch, stored):
    from edsl.coop import coop as coop_module

    survey = _colours("red", "blue").to_dict()
    answers = {
        "api/v0/object/pull": {"signed_url": "http://files.test/x"},
        "api/v0/object": {"json_string": json.dumps(survey), "object_type": "survey"},
    }
    if stored == "old format":
        answers["api/v0/object/pull"]["signed_url"] = ""
    client = coop_module.Coop(api_key="k", url="http://coop.test")
    monkeypatch.setattr(
        client, "_send_server_request", lambda uri, **kwargs: FakeResponse(body=answers[uri])
    )
    monkeypatch.setattr(client, "_resolve_server_response", lambda response: None)
    monkeypatch.setattr(
        coop_module.requests, "get", lambda url, timeout: FakeResponse(body=survey)
    )

    assert client.pull(str(uuid.uuid4()), "survey", raw=True) == survey


def test_a_transfer_adds_no_commit(package, coop, monkeypatch):
    from edsl.base import coop_accessor

    monkeypatch.setattr(
        coop_accessor.BoundCoopAccessor, "transfer_owner",
        lambda self, *args, **kwargs: {"status": "transferred"},
    )
    survey = _read(package)
    survey.coop.transfer_owner("carol@x.com")
    assert _package_head(package) == _head(coop.repo)
    assert gitpkg.status_lines(survey.git.worktree_path) == []


# --- What goes into a commit -------------------------------------------------


@pytest.mark.parametrize("branch", ["main", "other"])
@pytest.mark.parametrize("action", ["pull", "push"])
def test_a_symbolic_origin_main_moves_no_branch(
    package, coop, monkeypatch, action, branch
):
    _repack_with(package, lambda worktree: gitpkg.git(worktree, "branch", "other"))
    _commit_edit(package, "mine")
    _repack_with(
        package,
        lambda worktree: gitpkg.git(
            worktree, "symbolic-ref", git_catch_up.TRACKING_REF, f"refs/heads/{branch}"
        ),
    )
    refs = ("refs/heads/main", "refs/heads/other")
    before = [gitpkg.resolve_commit(_unpacked(package), ref) for ref in refs]
    if action == "pull":
        coop.editor_saves("theirs")
    symbolic, remote_git = [], git_catch_up._SharedRepo._remote_git

    def look_first(repo, *args):  # newer git writes to the ref in a push too
        symbolic.append(repo._ask_git("symbolic-ref", git_catch_up.TRACKING_REF))
        return remote_git(repo, *args)

    monkeypatch.setattr(git_catch_up._SharedRepo, "_remote_git", look_first)
    code, out = _ep(action, package)

    assert set(symbolic) == {None}
    assert (code == 0) == (action == "push"), out
    worktree = _unpacked(package)
    assert [gitpkg.resolve_commit(worktree, ref) for ref in refs] == before
    if action == "push":
        with pytest.raises(gitpkg.GitPackageError):
            gitpkg.git(worktree, "symbolic-ref", git_catch_up.TRACKING_REF)
        assert gitpkg.resolve_commit(worktree, git_catch_up.TRACKING_REF) == before[0]


@pytest.mark.parametrize("where", ["package", "machine"])
def test_an_ignore_rule_cannot_leave_a_question_out(
    package, coop, monkeypatch, tmp_path, where
):
    rules = "*.json\nsecret.txt\n"

    def keep_files_beside_it(worktree):
        if where == "package":
            (worktree / ".gitignore").write_text(rules)
            gitpkg.commit_paths(worktree, ".gitignore", message="rules")
        (worktree / "secret.txt").write_text("mine")
        (worktree / "metadata" / "notes.json").write_text("{}")

    if where == "machine":
        (tmp_path / "ignore").write_text(rules)
        (tmp_path / "gitconfig").write_text(f"[core]\n\texcludesFile = {tmp_path}/ignore\n")
        monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gitconfig"))
    _repack_with(package, keep_files_beside_it)
    survey = _read(package)
    survey.add_question(QuestionFreeText("extra", "Anything else?"))
    survey.git.save()
    survey.git.comments.add(body="Reviewed")

    code, out = _ep("push", package)

    assert code == 0, out
    assert "extra" in _read(package).question_names
    files = _plumbing(coop.repo, "ls-tree", "-r", "--name-only", "main").split()
    ignored = {"secret.txt", "metadata/notes.json", "metadata/comments.json"}
    assert not ignored & set(files)


def test_a_commit_that_lacks_part_of_the_survey_is_not_pushed(package, coop):
    _repack_with(  # git does not look at this file again
        package,
        lambda worktree: gitpkg.git(
            worktree, "update-index", "--assume-unchanged", "metadata/name.json"
        ),
    )
    head = _head(coop.repo)
    survey = _read(package)
    survey.name = "mine"

    with pytest.raises(git_catch_up.CatchUpError, match="nothing was sent"):
        survey.git.coop_push()

    assert _head(coop.repo) == head
    assert "content" not in coop.asked and coop.survey["name"] == "first"


def test_an_executable_file_in_the_repo_is_not_a_change(package, coop, tmp_path):
    other = _read(_clone(coop, tmp_path / "other.ep"))
    worktree = other.git.worktree_path
    gitpkg.git(worktree, "update-index", "--chmod=+x", "manifest.json")
    gitpkg.git(
        worktree, "-c", "user.name=T", "-c", "user.email=t@example.invalid",
        "commit", "-m", "executable",
    )
    gitpkg.git(worktree, "push", "origin", "main")
    _pulls_to_the_repos_head(coop, package, "first")

    assert gitpkg.status_lines(_unpacked(package)) == []
    _commit_edit(package, "mine")
    assert _name(package) == "mine"


def test_the_old_downloads_have_the_time_limit(monkeypatch):
    from edsl.coop import coop as coop_module

    survey, limits = Survey.example().to_dict(), []
    client = coop_module.Coop(api_key="k", url="http://coop.test")
    body = {"json_string": "load_from:http://files.test/x", "object_type": "survey"}
    monkeypatch.setattr(
        client, "_send_server_request", lambda **kwargs: FakeResponse(body=body)
    )
    monkeypatch.setattr(client, "_resolve_server_response", lambda response: None)

    def download(url, timeout="none given"):
        limits.append(timeout)
        return types.SimpleNamespace(status_code=200, text=json.dumps(survey))

    monkeypatch.setattr(coop_module.requests, "get", download)
    with coop_module.request_deadline(5):
        client.get(str(uuid.uuid4()), "survey", raw=True)
    client.get(str(uuid.uuid4()), "survey", raw=True)

    assert 4 < limits[0] <= 5 and limits[1] is None


def _rewrite_addresses(monkeypatch, tmp_path, rule, address):
    config = tmp_path / "gitconfig"
    config.write_text(f'[url "file://{tmp_path}/mirror"]\n\t{rule} = {address}\n')
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))


@pytest.mark.parametrize("rule", ["insteadOf", "pushInsteadOf"])
def test_git_goes_to_coops_address_whatever_the_machine_rewrites(
    package, coop, tmp_path, monkeypatch, rule
):
    coop.editor_saves("builder")
    _rewrite_addresses(monkeypatch, tmp_path, rule, f"file://{coop.host}")
    _pulls_to_the_repos_head(coop, package, "builder")
    _commit_edit(package, "mine")
    code, out = _ep("push", package)
    assert code == 0, out
    assert _head(coop.repo) == _package_head(package)


@pytest.mark.parametrize("rule", ["insteadOf", "pushInsteadOf"])
def test_the_key_goes_nowhere_when_the_whole_address_is_rewritten(
    package, coop, tmp_path, monkeypatch, rule
):
    _rewrite_addresses(monkeypatch, tmp_path, rule, f"file://{coop.repo}")
    survey = _read(package)
    with pytest.raises(git_catch_up.OtherAddress):
        git_catch_up._SharedRepo(survey.git, None)


def test_every_open_of_an_older_copy_tells(package, coop):
    coop.editor_saves("builder")
    code = (
        "import warnings\n"
        "from edsl.base import git_catch_up\n"
        "for _ in range(2):\n"
        "    git_catch_up._warn('Coop may have a newer version')\n"
    )
    ran = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert ran.stderr.count("UserWarning: Coop may have a newer version") == 2, ran.stderr
    assert len(ran.stderr.splitlines()) == 2, ran.stderr


def test_coop_requests_leave_stdout_to_the_program(capsys):
    from edsl.coop.coop import Coop, CoopServerResponseError

    stdout = sys.stdout
    refused = FakeResponse(401, {"detail": "Authorization header is missing"})
    refused.headers, refused.text = {}, "refused"
    with git_catch_up._coop_requests(5):
        assert sys.stdout is stdout
        with pytest.raises(CoopServerResponseError):
            Coop(api_key="k", url="http://coop.test")._resolve_server_response(refused)
    assert capsys.readouterr().out == ""


def test_a_large_survey_is_staged_in_short_commands(package, coop, monkeypatch):
    run_git, longest = gitpkg.run_git, []

    def run(command, *args, **kwargs):
        longest.append(sum(len(str(part)) + 1 for part in command))
        return run_git(command, *args, **kwargs)

    survey = _read(package)
    names = [f"a_question_with_quite_a_long_name_{n:04}" for n in range(500)]
    monkeypatch.setattr(
        survey_git, "_own_files", lambda path: [f"questions/{n}.json" for n in names]
    )
    worktree = survey.git.worktree_path
    for name in names:
        (worktree / "questions" / f"{name}.json").write_text("{}")
    monkeypatch.setattr(gitpkg, "run_git", run)
    survey.git._stage(worktree)
    assert max(longest) < 8000
    staged = _plumbing(worktree, "diff", "--cached", "--name-only").split()
    assert len(staged) == 500


def test_a_receipt_never_mixes_new_and_old_details(package, coop, monkeypatch):
    survey = _read(package)
    metadata, patched = coop.metadata, []
    coop.after_patch = lambda value: patched.append(value)

    def fails_after_the_patches(*args, **kwargs):
        if patched:
            raise RuntimeError("no connection")
        return {**metadata(*args, **kwargs), "alias_url": "http://coop.test/old"}

    monkeypatch.setattr(coop, "metadata", fails_after_the_patches)
    info = survey.git.coop_push(alias="new-name")["coop_info"]
    assert info["alias"] == "new-name"
    assert "alias_url" not in info and "last_updated_ts" not in info


def test_ignored_comments_stay_out_of_the_repo(package, coop):
    def ignore_comments(worktree):
        (worktree / ".gitignore").write_text("metadata/comments.json\n")
        gitpkg.commit_paths(worktree, ".gitignore", message="rules")
        (worktree / "metadata" / "comments.json").write_text("[]")

    _repack_with(package, ignore_comments)
    _commit_edit(package, "mine")
    code, out = _ep("push", package)

    assert code == 0, out
    files = _plumbing(coop.repo, "ls-tree", "-r", "--name-only", "main").split()
    assert "metadata/name.json" in files and "metadata/comments.json" not in files


def test_a_pull_after_a_checkout_brings_the_object_along(package, coop):
    survey = _read(package)
    survey.git.branch("trial")
    survey.git.switch("trial")
    survey.name = "trial"
    survey.git.save()
    survey.git.checkout("main")

    survey.git.coop_pull()

    assert survey.name == "first"


def test_a_survey_coop_cannot_store_does_not_reach_git(package, coop):
    head = _head(coop.repo)
    survey = _read(package)
    survey.add_question(
        QuestionNumerical("many", "How many?", min_value=0, max_value=float("inf"))
    )

    with pytest.raises(git_catch_up.CatchUpError, match="nothing was sent"):
        survey.git.coop_push()

    assert _head(coop.repo) == head


def test_the_receipt_names_the_commit_that_was_pushed(package, coop, monkeypatch):
    survey = _read(package)
    survey.name = "mine"
    push = git_catch_up._SharedRepo.push

    def save_again_then_push(repo, commit):
        survey.name = "later"
        survey.git.save()
        push(repo, commit)

    monkeypatch.setattr(git_catch_up._SharedRepo, "push", save_again_then_push)
    receipt = survey.git.coop_push()

    assert receipt["git"]["commit"] == receipt["commit"] == _head(coop.repo)


def test_a_push_of_a_new_wording_gets_no_commit_on_top(package, coop):
    survey = _read(package)
    survey.questions[0].question_text = "Another wording?"
    survey.git.coop_push()
    assert _head(coop.repo) == survey.git.commit
    survey.git.coop_pull()
    assert survey.questions[0].question_text == "Another wording?"


def test_a_retry_after_an_old_survey_landed_on_top_names_the_edit(package, coop, tmp_path):
    other = _clone(coop, tmp_path / "other.ep")
    _commit_edit(package, "mine")
    coop.fail_patches = 1
    code, _ = _ep("push", package)
    assert code != 0
    mine = _package_head(package)
    coop.time += 1
    assert _ep("pull", other)[0] == 0
    assert _repo_name(coop) == "first"

    code, out = _ep("push", package)

    assert out["error"]["code"] == "PUSH_STOPPED"
    assert mine[:12] in out["error"]["message"]
    assert _ep("pull", package)[0] == 0
    survey = _read(package)
    survey.git.restore(mine[:12])
    assert survey.name == "mine"


def test_saving_elsewhere_during_a_push_does_not_break_it(package, coop, tmp_path, monkeypatch):
    survey = _read(package)
    survey.name = "mine"
    push = git_catch_up._SharedRepo.push

    def push_then_save_elsewhere(repo, commit):
        push(repo, commit)
        survey.git.save(tmp_path / "other.ep")

    monkeypatch.setattr(git_catch_up._SharedRepo, "push", push_then_save_elsewhere)
    survey.git.coop_push()
    assert coop.survey["name"] == _repo_name(coop) == "mine"


def test_the_way_to_combine_shows_every_commit_of_ones_own(package, coop):
    base = _package_head(package)
    _commit_edit(package, "one")
    _commit_edit(package, "two")
    coop.editor_saves("builder")
    code, out = _ep("push", package)
    assert out["error"]["code"] == "PUSH_STOPPED"
    assert f"--from-ref {base[:12]}" in out["error"]["message"]
    code, out = _ep("surveys", "diff", package, "--from-ref", base[:12])
    assert code == 0, out


def test_the_receipt_names_the_address_that_was_used(package, coop, tmp_path, monkeypatch):
    _rewrite_addresses(monkeypatch, tmp_path, "insteadOf", f"file://{coop.host}")
    _commit_edit(package, "mine")
    code, out = _ep("push", package)
    assert code == 0, out
    assert out["data"]["remote_url"] == f"file://{coop.repo}"


def test_pushing_again_after_a_new_wording_makes_no_commit(package, coop):
    survey = _read(package)
    survey.questions[0].question_text = "Another wording?"
    survey.git.coop_push()
    pushed = _package_head(package)

    code, out = _ep("push", package)

    assert code == 0, out
    assert _package_head(package) == _head(coop.repo) == pushed


def test_a_fresh_clone_is_up_to_date_and_opens_without_a_warning(package, coop, tmp_path):
    _commit_edit(package, "mine")
    assert _ep("push", package)[0] == 0
    code, out = _ep("clone", f"file://{coop.repo}", "--path", tmp_path / "one.ep")
    assert code == 0, out
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        Survey.git.load(tmp_path / "one.ep")

    coop.saves(_named("builder"))
    code, out = _ep("clone", f"file://{coop.repo}", "--path", tmp_path / "two.ep")
    assert code == 0, out
    assert _name(tmp_path / "two.ep") == _repo_name(coop) == "builder"


def test_a_clone_works_when_coop_cannot_be_asked(package, coop, tmp_path):
    coop.down = True
    code, out = _ep("clone", f"file://{coop.repo}", "--path", tmp_path / "copy.ep")
    assert code == 0 and "could not be asked" in out["warnings"][0]
    assert _name(tmp_path / "copy.ep") == "first"


@pytest.mark.parametrize("problem", ["down", "refused", "own work"])
def test_the_json_of_a_pull_has_the_warning(package, coop, problem):
    if problem == "down":
        coop.down = True
    else:
        coop.saves(_named("builder"))
        coop.route = 503
        if problem == "own work":
            _commit_edit(package, "mine")
    code, out = _ep("pull", package)
    assert code == 0 and "Coop" in out["warnings"][0]


def test_the_json_of_a_good_pull_has_no_warning(package, coop):
    coop.saves(_named("builder"))
    code, out = _ep("pull", package)
    assert code == 0 and out["warnings"] == []


def test_a_newer_push_stays_on_top_when_coop_knows_its_own_commit(package, coop, tmp_path):
    """``in_sync`` names the commit with Coop's survey, which may not be the
    newest: here a push reached git but not Coop."""
    other = _clone(coop, tmp_path / "other.ep")
    known = {"status": "in_sync", "head_sha": _head(coop.repo)}
    _commit_edit(package, "mine")
    coop.fail_patches = 1
    assert _ep("push", package)[0] != 0
    coop.time += 1  # the same survey was saved again on Coop
    coop.catch_up = lambda: known

    code, out = _ep("pull", other)
    assert code == 0 and out["warnings"] == []
    assert _name(other) == _repo_name(coop) == "mine"

    coop.catch_up = lambda real=CoopState.catch_up: (
        real(coop) if coop.survey["name"] == "mine" else known
    )
    code, out = _ep("push", package)
    assert code == 0, out
    assert coop.survey["name"] == _repo_name(coop) == "mine"
    assert _package_head(package) == _head(coop.repo)


def test_a_clone_never_replaces_a_file_that_was_put_there_meanwhile(
    package, coop, tmp_path, monkeypatch
):
    """Bringing the clone up to date takes a while: it is written once, at the end."""
    path, pull = tmp_path / "copy.ep", git_catch_up.pull

    def put_a_file_there(git, *args):
        path.unlink(missing_ok=True)
        path.write_bytes(b"somebody's work")
        return pull(git, *args)

    monkeypatch.setattr(git_catch_up, "pull", put_a_file_there)
    code, out = _ep("clone", f"file://{coop.repo}", "--path", path)
    assert path.read_bytes() == b"somebody's work"
    assert code != 0 and "already exists" in out["error"]["message"]
    assert [p.name for p in tmp_path.glob(".*")] == []


def test_a_clone_that_cannot_be_brought_up_to_date_names_its_own_file(package, coop, tmp_path):
    coop.route = 503
    coop.saves(_named("builder"))
    path = tmp_path / "a copy.ep"
    code, out = _ep("clone", f"file://{coop.repo}", "--path", path)
    assert code == 0 and str(path) in out["warnings"][0]
    assert out["data"]["path"] == str(path)
    assert out["data"]["commit"] == _package_head(path)


def test_saving_elsewhere_early_in_a_push_does_not_break_it(package, coop, tmp_path, monkeypatch):
    survey = _read(package)
    survey.name = "mine"
    make = git_catch_up._SharedRepo.__init__

    def make_then_save_elsewhere(repo, *args):
        make(repo, *args)
        survey.git.save(tmp_path / "other.ep")

    monkeypatch.setattr(git_catch_up._SharedRepo, "__init__", make_then_save_elsewhere)
    survey.git.coop_push()
    assert coop.survey["name"] == _repo_name(coop) == "mine"
    assert _package_head(package) == _head(coop.repo)
    _pulls_to_the_repos_head(coop, package, "mine")
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        Survey.git.load(package)


def test_coop_pull_without_network_stops_when_there_are_unsaved_edits(package, coop):
    survey = _read(package)
    survey.name = "not saved"
    coop.down = True
    with pytest.raises(git_catch_up.CatchUpError, match="not saved"):
        survey.git.coop_pull()


def test_the_way_to_combine_never_names_an_older_backup(package, coop):
    old = package.with_name("survey.backup.ep")
    old.write_bytes(b"an older backup")
    _commit_edit(package, "mine")
    coop.editor_saves("theirs")
    message = _ep("pull", package)[1]["error"]["message"]
    move, clone, diff, _ = re.findall(r"`([^`]+)`", message)
    subprocess.run(move, shell=True, check=True)
    assert old.read_bytes() == b"an older backup" and not package.exists()
    assert _ep(*shlex.split(clone)[1:])[0] == 0
    assert "mine" in json.dumps(_ep(*shlex.split(diff)[1:])[1])


def test_the_receipt_of_a_push_of_a_saved_edit_says_it_was_pushed(package, coop):
    _commit_edit(package, "mine")
    code, out = _ep("push", package)
    assert code == 0 and coop.survey["name"] == "mine"
    assert out["data"]["message"] == "pushed main to origin"
    assert out["data"]["result"]["status"] == "ok"


def test_a_file_that_cannot_be_written_after_the_git_push_is_told_apart(
    package, coop, monkeypatch
):
    _commit_edit(package, "mine")
    survey = _read(package)
    before = coop.survey

    def no_space():
        raise OSError("no space left")

    monkeypatch.setattr(survey.git.__class__, "_pack_archive", lambda self: no_space())
    monkeypatch.setattr(survey.git.__class__, "save", lambda self, *a, **k: {
        "commit": self.commit, "status": "unchanged", "message": "no changes"})
    with pytest.raises(git_catch_up.CatchUpError, match="git repo has your version") as stopped:
        survey.git.coop_push()
    assert "no space left" in str(stopped.value) and coop.survey == before


def test_a_save_during_a_push_is_kept_however_its_path_is_written(
    package, coop, tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    survey = _read(package.name)
    survey.name = "mine"
    push = git_catch_up._SharedRepo._remote_git

    def save_during_the_push(repo, *args):
        push(repo, *args)
        if args[0] == "push":
            survey.name = "mine too"
            survey.git.save(package)

    monkeypatch.setattr(git_catch_up._SharedRepo, "_remote_git", save_during_the_push)
    survey.git.coop_push()
    assert _repo_name(coop) == "mine" and _name(package) == "mine too"


def test_a_clone_works_on_a_disk_without_hard_links(package, coop, tmp_path, monkeypatch):
    def no_links(*args, **kwargs):
        raise OSError("not supported")

    monkeypatch.setattr("os.link", no_links)
    path = _clone(coop, tmp_path / "copy.ep")
    assert _package_head(path) == _head(coop.repo)
    assert path.stat().st_mode == package.stat().st_mode
