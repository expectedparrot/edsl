"""A package handoff must describe the revision that ordinary EDSL readers open."""

import json
from zipfile import ZipFile

from click.testing import CliRunner

from edsl import Scenario, ScenarioList, Survey
from edsl.__main__ import app


def invoke(*args, exit_code=0):
    result = CliRunner().invoke(app, list(map(str, args)))
    assert result.exit_code == exit_code, result.output
    return json.loads(result.output)


def test_dirty_archive_validation_and_local_inspection(tmp_path):
    original = tmp_path / "source.ep"
    handoff = tmp_path / "handoff.ep"
    survey = Survey.example()
    survey.git.save(original, sync_coop=False)
    assert invoke("validate", "--file", original)["status"] == "ok"
    with ZipFile(original) as source, ZipFile(handoff, "w") as target:
        for entry in source.infolist():
            value = source.read(entry)
            if entry.filename == "questions/000001.json":
                data = json.loads(value)
                data["question_text"] = "Uncommitted wording"
                value = json.dumps(data).encode()
            target.writestr(entry, value)
    before = handoff.read_bytes()
    problem = invoke("validate", "--file", handoff, exit_code=5)["error"]
    assert problem["code"] == "PACKAGE_CONTENT_MISMATCH"
    (details,) = problem["details"]
    assert details == {
        "commit": survey.git.commit,
        "changed_files": ["questions/000001.json"],
    }
    for command in [
        ("inspect", handoff),
        ("surveys", "show", handoff),
        ("surveys", "questions", handoff, "--ref", "HEAD"),
    ]:
        response = invoke(*command)
        (warning,) = response["warnings"]
        assert warning["code"] == problem["code"]
        assert warning["changed_files"] == details["changed_files"]
        assert "Uncommitted wording" not in str(response["data"])
    assert handoff.read_bytes() == before


def test_other_object_type_and_untracked_sidecar(tmp_path):
    source = tmp_path / "baseline.ep"
    handoff = tmp_path / "incoming.ep"
    ScenarioList([Scenario({"route": "East"})]).git.save(source, sync_coop=False)
    with ZipFile(source, "a") as package:
        package.writestr("review-notes.txt", "For our next meeting.")
    assert invoke("validate", "--file", source)["status"] == "ok"
    with ZipFile(source) as package, ZipFile(handoff, "w") as target:
        name = "scenarios/000001.json"
        assert name in package.namelist()
        for item in package.infolist():
            if item.filename != name:
                target.writestr(item, package.read(item))
    assert invoke("validate", "--file", handoff, exit_code=5)["error"]["details"][0][
        "changed_files"
    ] == [name]


def test_check_uses_saved_revision_and_handles_checkout_line_endings(tmp_path):
    import subprocess

    from edsl.base.git_package import archived_content_changes

    survey = Survey.example()
    survey.git.save(tmp_path / "approved.ep", sync_coop=False)
    tree = survey.git.worktree_path
    name = "questions/000001.json"
    path = tree / name
    data = path.read_bytes().replace(b"\r\n", b"\n")
    path.write_bytes(data.replace(b"\n", b"\r\n"))
    assert archived_content_changes(tree, survey.git.commit) == []
    subprocess.run(["git", "-C", str(tree), "update-index", "--assume-unchanged", name], check=True)
    question = json.loads(data)
    question["question_text"] = "New question wording"
    path.write_text(json.dumps(question), encoding="utf-8")
    assert archived_content_changes(tree, survey.git.commit) == [name]
