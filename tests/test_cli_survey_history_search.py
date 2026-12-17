import json

import pytest
from click.testing import CliRunner

from edsl import QuestionFreeText, QuestionMultipleChoice, Survey
from edsl.__main__ import app
from edsl.instructions import Instruction


def find(path, clues, *options, code=0):
    args = ["surveys", "find-revisions", str(path)]
    for clue in clues:
        args.extend(["--question", json.dumps(clue)])
    response = CliRunner().invoke(app, [*args, *map(str, options)])
    assert response.exit_code == code, response.output
    return json.loads(response.output)


@pytest.fixture
def history(tmp_path):
    path = tmp_path / "clinic.ep"
    for i, (choices, ending) in enumerate(
        [
            (["B", "A"], "Monday?"),
            (["A", "B"], "Monday?"),
            (["A", "B"], "Tuesday?"),
        ]
    ):
        survey = Survey(
            [
                Instruction(name="guide", text=f"Orientation for session {i}"),
                QuestionMultipleChoice(
                    question_name="arrival",
                    question_text="Which?",
                    question_options=choices,
                ),
                QuestionFreeText(question_name="note", question_text=ending),
            ]
        )
        survey.add_targeted_memory("note", "arrival")
        survey.add_skip_rule("note", "{{ arrival.answer }} == 'B'")
        receipt = survey.git.save(path, message=f"Draft {i}")
        if i == 1:
            matching_commit = receipt["commit"]
    return path, matching_commit


def test_recover_whole_revision_from_separate_clues(history, tmp_path):
    path, commit = history
    original = path.read_bytes()
    output_path = tmp_path / "handoff" / "archive.ep"
    report = find(
        path,
        [
            {"question_text": "Which?", "question_options": ["A", "B"]},
            {"question_text": "Monday?"},
        ],
        "--output",
        output_path,
    )["data"]
    assert (report["revision_count"], report["match_count"]) == (3, 1)
    assert report["matches"][0]["commit"] == report["saved"]["source_commit"] == commit
    assert (
        Survey.git.load(output_path).to_dict()
        == Survey.git.load(path, ref=commit).to_dict()
    )
    assert original == path.read_bytes()


def test_all_revisions_count_even_if_list_limited_and_no_arbitrary_export(
    history, tmp_path
):
    path, _ = history
    clues = [{"question_name": "arrival"}]
    data = find(path, clues, "--limit", 1)["data"]
    assert data["match_count"] == 3
    assert [m["message"] for m in data["matches"]] == ["Draft 2"]
    target = tmp_path / "unused.ep"
    for criteria, count in [
        (clues, 3),
        ([{"question_text": "Monday?", "question_name": "arrival"}], 0),
    ]:
        failure = find(path, criteria, "--limit", 1, "--output", target, code=5)[
            "error"
        ]
        assert failure["code"] == "REVISION_NOT_UNIQUE"
        assert failure["details"][0]["match_count"] == count
        assert not target.exists()
    assert find(path, [{"name": "guide"}])["data"]["match_count"] == 0


def test_reject_invalid_clues_collisions_and_unpacked_destination(history, tmp_path):
    path, _ = history
    original = path.read_bytes()
    assert find(path, [{}], code=2)["error"]["code"] == "USAGE_ERROR"
    assert find(path, ["word"], code=2)["error"]["code"] == "USAGE_ERROR"
    assert find(path, [{"question_options": None}])["data"]["match_count"] == 0
    assert (
        find(path, [{"question_text": "Which?"}], "--output", path, code=2)["error"][
            "code"
        ]
        == "USAGE_ERROR"
    )
    assert original == path.read_bytes()
    from edsl.base import git_package
    import shutil

    tree = git_package.unpack_package_archive(path, package_suffix=".ep")
    try:
        assert find(tree, [{"question_text": "Monday?"}])["data"]["match_count"] == 2
        assert (
            find(
                tree,
                [{"question_text": "Which?"}],
                "--output",
                tree / "alias.ep",
                code=2,
            )["status"]
            == "error"
        )
        assert not (tree / "alias.ep").exists()
    finally:
        shutil.rmtree(tree)


def test_match_nested_json_types_and_key_order():
    from edsl.cli_commands.survey_history_search import _matches

    fields = {"settings": json.dumps({"pins": [0, True], "note": None}, sort_keys=True)}
    assert _matches({"settings": {"note": None, "pins": [0, True]}}, fields)
    assert not _matches({"settings": {"note": None, "pins": [False, 1]}}, fields)
    assert not _matches({}, {"settings": "null"})


def test_export_preserves_saved_fields_and_strips_remote_identity(history, tmp_path):
    import shutil
    from zipfile import ZipFile

    from edsl.base import git_package

    path, _ = history
    tree = git_package.unpack_package_archive(path, package_suffix=".ep")
    try:
        manifest = git_package.read_manifest_file(tree)
        manifest.update(
            object_uuid="source-only-id", remote_url="https://example.invalid/source"
        )
        git_package.write_manifest_dict(tree, manifest)
        first = f"questions/{manifest['question_order'][1]}.json"
        record = json.loads((tree / first).read_text())
        record["permissive"] = True
        (tree / first).write_text(json.dumps(record))
        (tree / "metadata" / "field_notes.json").write_text('{"revision": 4}')
        (tree / "coop_info.json").write_text('{"uuid": "source-only-id"}')
        git_package.commit_paths(tree, ".", message="Enable permissive answers")
        target = tmp_path / "copy.ep"
        find(tree, [{"permissive": True}], "--output", target)
        with ZipFile(target) as archive:
            assert json.loads(archive.read(first)) == record
            assert json.loads(archive.read("metadata/field_notes.json")) == {
                "revision": 4
            }
            exported_manifest = json.loads(archive.read("manifest.json"))
            assert exported_manifest["question_order"] == manifest["question_order"]
            assert (
                "object_uuid" not in exported_manifest
                and "remote_url" not in exported_manifest
            )
            assert "coop_info.json" not in archive.namelist()
        assert find(target, [{"permissive": True}])["data"]["revision_count"] == 1
    finally:
        shutil.rmtree(tree)
