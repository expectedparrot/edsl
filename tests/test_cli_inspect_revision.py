import base64
import gzip
import json
import shlex
import subprocess

from click.testing import CliRunner

from edsl import FileStore, QuestionFreeText, Scenario, ScenarioList, Survey
from edsl.__main__ import app
from edsl.base.git_accessor import GitBackedInstanceAccessor


def inspect(*args, code=0):
    result = CliRunner().invoke(app, ["inspect", *map(str, args)])
    assert result.exit_code == code, result.output
    return result.output


def test_revision_recovers_independent_package_and_summary(tmp_path, monkeypatch):
    source = tmp_path / "study.ep"
    destination = tmp_path / "spring.ep"
    for name in ("spring", "summer"):
        Survey(
            [QuestionFreeText(question_name=name, question_text=f"Why {name}?")]
        ).git.save(source, message=name)
    original = source.read_bytes()

    def reject_sync(*args, **kwargs):
        raise AssertionError("Local historical inspection contacted Coop")

    monkeypatch.setattr(
        GitBackedInstanceAccessor, "_coop_pull_if_remote_updated", reject_sync
    )
    receipt = json.loads(inspect(source, "--ref", "HEAD~1", "--save", destination))[
        "data"
    ]
    assert receipt["question_names"] == ["spring"]
    old = Survey.git.load(source, ref="HEAD~1", sync_coop=False)
    assert receipt["revision"]["ref"] == "HEAD~1"
    assert receipt["revision"]["commit"] == old.git.commit
    assert shlex.split(receipt["revision"]["preview_command"]) == [
        "ep",
        "inspect",
        str(source),
        "--ref",
        old.git.commit,
        "--markdown",
    ]
    restored = Survey.git.load(destination, sync_coop=False)
    assert restored == old
    assert receipt["saved"]["commit"] == restored.git.commit
    kinds = subprocess.check_output(
        [
            "git",
            "-C",
            str(restored.git.worktree_path),
            "cat-file",
            "--batch-all-objects",
            "--batch-check=%(objecttype)",
        ],
        text=True,
    ).splitlines()
    assert kinds.count("commit") == 1
    assert "Why spring?" in inspect(source, "--ref", old.git.commit[:10], "--markdown")
    assert json.loads(inspect(source, "--ref", "HEAD"))["data"]["question_names"] == [
        "summer"
    ]

    standalone = destination.read_bytes()
    assert (
        json.loads(inspect(source, "--ref", "HEAD", "--save", destination, code=2))[
            "status"
        ]
        == "error"
    )
    assert (
        json.loads(inspect(source, "--ref", "HEAD~1", "--save", source, code=2))[
            "status"
        ]
        == "error"
    )
    missing = tmp_path / "missing.ep"
    assert (
        json.loads(inspect(source, "--ref", "unknown", "--save", missing, code=1))[
            "status"
        ]
        == "error"
    )
    assert not missing.exists()
    assert source.read_bytes() == original
    assert destination.read_bytes() == standalone


def test_historical_filestore_bytes_follow_selected_revision(tmp_path):
    attachment = tmp_path / "notice.txt"
    package = tmp_path / "notices.ep"
    for contents in ("pilot", "revised"):
        attachment.write_text(contents)
        ScenarioList([Scenario({"notice": FileStore(str(attachment))})]).git.save(
            package, message=contents
        )
    attachment.unlink()
    copy = tmp_path / "pilot.ep"
    inspect(package, "--ref", "HEAD~1", "--save", copy)
    old = ScenarioList.git.load(copy, sync_coop=False)
    assert base64.b64decode(old[0]["notice"].base64_string) == b"pilot"
    compressed = tmp_path / "pilot.json.gz"
    inspect(package, "--ref", "HEAD~1", "--save", compressed)
    with gzip.open(compressed, "rt", encoding="utf8") as stream:
        assert json.load(stream) == old.to_dict()
    assert (
        json.loads(inspect(package, "--ref", "HEAD~1", "--save", "-")) == old.to_dict()
    )
