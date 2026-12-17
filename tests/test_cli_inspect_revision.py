import base64
import csv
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


def test_results_followups_keep_the_inspected_commit(tmp_path, monkeypatch):
    from edsl import Agent, Model, Results, Scenario
    from edsl.prompts import Prompt
    from edsl.results.result import Result

    path = tmp_path / "board results.ep"
    survey = Survey(
        [QuestionFreeText(question_name="feedback", question_text="Review the sign.")]
    )

    def save(label):
        row = Result(
            agent=Agent(),
            model=Model("test"),
            scenario=Scenario({"site": "West"}),
            iteration=0,
            survey=survey,
            answer={"feedback": label},
            prompt={"feedback_user_prompt": Prompt(f"Prompt for {label}.")},
        )
        Results(survey=survey, data=[row]).git.save(
            path, message=label, sync_coop=False, allow_new_commit=True
        )

    def reject_sync(*args, **kwargs):
        raise AssertionError("Reading a historical Results commit contacted Coop")

    monkeypatch.setattr(
        GitBackedInstanceAccessor, "_coop_pull_if_remote_updated", reject_sync
    )
    save("signed")
    save("replacement")
    receipt = json.loads(inspect(path, "--ref", "HEAD~1"))["data"]
    commit = receipt["revision"]["commit"]
    markdown = inspect(path, "--ref", "HEAD~1", "--markdown")
    assert receipt["commands"]["inspect_recorded_prompts"] in markdown
    save("later update")
    original = path.read_bytes()

    def follow(command):
        words = shlex.split(command)
        assert words[words.index("--ref") + 1] == commit
        result = CliRunner().invoke(app, words[1:])
        assert result.exit_code == 0, result.output
        return json.loads(result.output)["data"]

    prompts = follow(receipt["commands"]["inspect_recorded_prompts"])["data"]
    assert prompts[0]["answer.feedback"] == "signed"
    assert "Prompt for signed." in str(prompts[0]["prompt.feedback_user_prompt"])
    assert (
        follow(receipt["commands"]["review"])["representative_rows"][0][
            "answer.feedback"
        ]
        == "signed"
    )
    for command in receipt["command_templates"].values():
        cmd = (
            command.replace("ANSWER_COLUMN", "answer.feedback")
            .replace("SECOND_GROUP_COLUMN", "model.model")
            .replace("GROUP_COLUMN", "scenario.site")
        )
        assert follow(cmd)["representative_rows"][0]["answer.feedback"] == "signed"
    report = tmp_path / "signed.csv"
    export = CliRunner().invoke(
        app,
        [
            "results",
            "export",
            str(path),
            "--ref",
            commit,
            "--field",
            "prompt.feedback_user_prompt",
            "Wording",
            "--field",
            "answer.feedback",
            "Decision",
            "--output",
            str(report),
        ],
    )
    assert export.exit_code == 0, export.output
    with report.open(newline="") as stream:
        assert list(csv.reader(stream)) == [
            ["Wording", "Decision"],
            ["Prompt for signed.", "signed"],
        ]
    long_report = tmp_path / "signed-long.csv"
    export = CliRunner().invoke(app, [
        "results", "export", str(path), "--ref", commit,
        "--long", "--question-type", "free_text", "--answered-only",
        "--field", "question_name", "Question", "--field", "answer", "Decision",
        "--output", str(long_report),
    ])
    assert export.exit_code == 0, export.output
    with long_report.open(newline="") as stream:
        assert list(csv.reader(stream)) == [
            ["Question", "Decision"], ["feedback", "signed"],
        ]
    assert path.read_bytes() == original
    monkeypatch.undo()
    ordinary = json.loads(inspect(path))["data"]["commands"]
    assert all("--ref" not in cmd for cmd in ordinary.values())
    fresh = CliRunner().invoke(
        app, shlex.split(ordinary["inspect_recorded_prompts"])[1:]
    )
    assert (
        json.loads(fresh.output)["data"]["data"][0]["answer.feedback"] == "later update"
    )

    for cmd in ["review", "select"]:
        runner = CliRunner()
        invalid = runner.invoke(app, ["results", cmd, str(path), "--ref", "--invalid"])
        assert invalid.exit_code == 2 and "ep log" in invalid.output
        missing = runner.invoke(
            app, ["results", cmd, str(path), "--ref", "unknown-revision"]
        )
        assert missing.exit_code != 0
        serialized = tmp_path / "responses.json"
        serialized.write_text("{}")
        incompatible = runner.invoke(
            app, ["results", cmd, str(serialized), "--ref", "HEAD"]
        )
        assert (
            incompatible.exit_code == 2 and "local Results .ep" in incompatible.output
        )
