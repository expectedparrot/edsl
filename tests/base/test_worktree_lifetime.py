"""Temporary Git repositories should live as long as their owners."""

import copy
import gc
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import pytest

from edsl import QuestionYesNo, Survey
from edsl.base import git_package
from edsl.surveys.survey_git import SurveyGitError


pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="requires git")


@pytest.fixture
def scratch(tmp_path, monkeypatch):
    directory = tmp_path / "scratch"
    directory.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(directory))
    return directory


def make_survey():
    return Survey([QuestionYesNo(question_name="visit", question_text="Return?")])


def test_shared_checkout_survives_until_last_user(tmp_path, scratch):
    path = tmp_path / "quiz.ep"
    original = make_survey()
    original.save(path)
    revision = original.git._load_from_worktree()
    shared = original.git.worktree_path
    assert shared == revision.git.worktree_path
    separate = Survey.git.open(path)
    assert separate.path != shared

    del original
    gc.collect()
    assert revision.git.log()[0]["commit"] == revision.git.commit
    del revision
    gc.collect()
    assert not shared.exists()
    assert separate.log()
    del separate
    gc.collect()
    assert not list(scratch.glob("edsl-*.ep-*"))
    assert path.is_file()


def test_repeated_save_and_load(tmp_path, scratch):
    path = tmp_path / "quiz.ep"
    survey = make_survey()
    survey.save(path)
    first = survey.git.worktree_path
    survey.save(tmp_path / "next.ep")
    for _ in range(5):
        assert Survey.load(path).question_names == ["visit"]
    gc.collect()
    assert not first.exists()
    assert list(scratch.glob("edsl-*.ep-*")) == [survey.git.worktree_path]
    assert survey.git.log()


def test_normal_exit_cleans_even_live_objects_and_preserves_explicit_unpack(
    tmp_path, scratch
):
    path = tmp_path / "quiz.ep"
    env = dict(os.environ, TMPDIR=str(scratch), EDSL_TRACKING="false")
    subprocess.run(
        [
            sys.executable,
            "-c",
            """from edsl import Survey, QuestionYesNo
survey = Survey([QuestionYesNo(question_name="x", question_text="OK?")])
survey.save("quiz.ep")
loads = [Survey.load("quiz.ep") for _ in range(3)]
package = Survey.git.open("quiz.ep")
""",
        ],
        cwd=tmp_path,
        env=dict(env, PYTHONPATH=os.pathsep.join(map(str, sys.path))),
        check=True,
    )
    assert path.is_file()
    assert not list(scratch.glob("edsl-*.ep-*"))
    result = subprocess.run(
        [sys.executable, "-m", "edsl", "unpack", str(path)],
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    directory = Path(json.loads(result.stdout)["data"]["path"])
    assert directory.parent.resolve() == scratch.resolve()
    assert (directory / "manifest.json").is_file()


def test_caller_owned_paths_survive(tmp_path, scratch):
    survey = make_survey()
    path = tmp_path / "quiz.ep"
    survey.save(path)
    explicit = git_package.unpack_package_archive(path, package_suffix=".ep")
    package = git_package.GitPackage(
        explicit, package_suffix=".ep", object_type="Survey"
    )
    assert package.log()
    del package, survey
    gc.collect()
    assert (explicit / "manifest.json").is_file()
    assert path.is_file()


def test_failure_does_not_leave_clone_or_unreadable_revision(tmp_path, scratch):
    path = tmp_path / "quiz.ep"
    make_survey().save(path)
    with pytest.raises(SurveyGitError, match="missing-revision"):
        Survey.git.load(path, ref="missing-revision")
    with pytest.raises(git_package.GitPackageError):
        git_package.clone_package(
            str(tmp_path / "no-repo"), tmp_path / "failed.ep", package_suffix=".ep"
        )
    gc.collect()
    assert not list(scratch.glob("edsl-*.ep-*"))


@pytest.mark.skipif(not hasattr(os, "fork"), reason="requires fork")
def test_forked_worker_cannot_remove_parent_checkout(tmp_path, scratch):
    survey = make_survey()
    survey.save(tmp_path / "quiz.ep")
    pid = os.fork()
    if pid == 0:
        del survey
        gc.collect()
        os._exit(0)
    assert os.waitpid(pid, 0)[1] == 0
    assert survey.git.log()


def test_retained_copy_and_replaced_directory(tmp_path, scratch):
    survey = make_survey()
    path = tmp_path / "quiz.ep"
    survey.save(path)
    checkout = survey.git.worktree_path
    second = copy.deepcopy(survey)
    del survey
    gc.collect()
    assert second.git.log()
    checkout.rename(tmp_path / "moved")
    checkout.mkdir()
    keep = checkout / "not-an-edsl-file"
    keep.write_text("untouched")
    del second
    gc.collect()
    assert keep.read_text() == "untouched"


def test_clone_releases_transient_checkout(tmp_path, scratch):
    source = make_survey()
    source.save(tmp_path / "quiz.ep")
    cloned = Survey.git.clone(str(source.git.worktree_path), tmp_path / "clone.ep")
    assert cloned.git.log()
    assert set(scratch.glob("edsl-*.ep-*")) == {
        source.git.worktree_path,
        cloned.git.worktree_path,
    }
    del cloned, source
    gc.collect()
    assert not list(scratch.glob("edsl-*.ep-*"))
