import json
from copy import deepcopy
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest

from edsl import (
    QuestionFreeText,
    QuestionLinearScale,
    QuestionMultipleChoice,
    Survey,
)
from edsl.surveys import SurveyGitError, SurveyGitNestedRepoWarning
from edsl.surveys.exceptions import SurveyError
from edsl.base.base_exception import BaseException as EDSLBaseException


pytestmark = pytest.mark.skipif(
    shutil.which("git") is None, reason="Survey git package tests require git"
)


def _package_json(package_path: Path, member: str):
    with zipfile.ZipFile(package_path) as archive:
        return json.loads(archive.read(member).decode())


def _package_names(package_path: Path) -> set[str]:
    with zipfile.ZipFile(package_path) as archive:
        return set(archive.namelist())


def test_survey_git_error_uses_survey_exception_hierarchy():
    assert issubclass(SurveyGitError, SurveyError)
    assert issubclass(SurveyGitError, EDSLBaseException)
    assert issubclass(SurveyGitNestedRepoWarning, UserWarning)


def test_scale_direction_policy_survives_ep_package_round_trip(tmp_path):
    question = QuestionLinearScale(
        question_name="rating",
        question_text="How would you rate it?",
        question_options=[1, 2, 3],
    )
    survey = Survey([question]).randomize_scale_direction("rating")
    package_path = tmp_path / "scale.ep"

    survey.git.save(package_path, message="add scale randomization")
    restored = Survey.git.load(package_path)

    assert restored.scale_direction_randomization == survey.scale_direction_randomization
    assert "metadata/scale_direction_randomization.json" in _package_names(package_path)


def test_survey_git_save_default_path_and_load_round_trip(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    survey = Survey.example()

    info = survey.git.save()

    package_path = tmp_path / "survey.ep"
    assert info["status"] == "ok"
    assert info["path"] == "survey.ep"
    assert package_path.is_file()
    names = _package_names(package_path)
    assert ".git/HEAD" in names
    assert "manifest.json" in names
    assert "questions/000001.json" in names
    assert "metadata/memory_plan.json" in names
    assert "metadata/rule_collection.json" in names
    assert "metadata/question_groups.json" in names

    manifest = _package_json(package_path, "manifest.json")
    assert manifest["format"] == "edsl.survey.git_package"
    assert manifest["edsl_class_name"] == "Survey"
    assert manifest["object_type"] == "Survey"
    assert manifest["question_order"] == ["000001", "000002", "000003"]
    assert "edsl_version" in manifest

    loaded = Survey.git.load(package_path)
    assert loaded == survey
    assert loaded.git.path == package_path


def test_survey_git_save_accepts_stem_and_validate(tmp_path):
    package_stem = tmp_path / "customer_survey"
    expected_path = tmp_path / "customer_survey.ep"
    survey = Survey.example()

    info = survey.git.save(package_stem, message="initial survey")

    assert info["path"] == str(expected_path)
    assert expected_path.is_file()
    assert survey.git.validate() == {"status": "ok", "errors": []}


def test_survey_git_package_html(tmp_path):
    package_path = tmp_path / "survey.ep"
    html_path = tmp_path / "survey.html"
    survey = Survey.example()
    survey.git.save(package_path)
    survey.git._write_coop_info_and_commit(
        {
            "uuid": "survey-uuid",
            "url": "https://www.expectedparrot.com/content/survey-uuid",
            "alias_url": "https://www.expectedparrot.com/content/alice/shared-survey",
            "alias": "shared-survey",
            "description": "A shared survey",
            "owner": "alice",
        },
        message="Add Coop info",
    )

    html = Survey.git.open(package_path).html(filename=html_path)

    assert "<title>EDSL Survey</title>" in html
    assert "Expected Parrot" in html
    assert "Expected Parrot Server" in html
    assert "remote-meta" in html
    assert "copy-mini" in html
    assert "object alias" in html
    assert "owner" in html
    assert "survey-uuid" in html
    assert "alice/shared-survey" in html
    assert "alias URL" in html
    assert "https://www.expectedparrot.com/content/alice/shared-survey" in html
    assert "shared-survey" in html
    assert "A shared survey" in html
    assert "alice" in html
    assert '"href": "https://www.expectedparrot.com/content/survey-uuid"' in html
    assert 'target="_blank"' in html
    assert "survey-question-table" in html
    assert "flow-diagram" in html
    assert "flow_diagram" in html
    assert "Flow and skip logic" in html
    assert html_path.read_text(encoding="utf-8") == html


def test_survey_git_package_html_shows_versions(tmp_path):
    package_path = tmp_path / "versioned.survey.ep"
    first_survey = Survey(
        [QuestionFreeText(question_name="q0", question_text="First?")]
    )
    first = first_survey.git.save(package_path, message="initial survey")

    second_survey = first_survey.add_question(
        QuestionFreeText(question_name="q1", question_text="Second?")
    )
    second = second_survey.git.save(package_path, message="add second question")

    html = Survey.git.open(package_path).html()

    assert "Versions" in html
    assert "version-list" in html
    assert "initial survey" in html
    assert "add second question" in html
    assert first["commit"][:8] in html
    assert second["commit"][:8] in html
    data_json = html.split("const DATA = ", 1)[1].split(";\n", 1)[0]
    data = json.loads(data_json)
    version_by_message = {version["message"]: version for version in data["versions"]}
    assert version_by_message["initial survey"]["index"] == 1
    assert version_by_message["add second question"]["index"] == 2
    assert version_by_message["initial survey"]["diff"]["label"] == "Initial version"
    second_diff = version_by_message["add second question"]["diff"]
    assert second_diff["label"] == "Changes from v1"
    assert second_diff["summary"][0]["kind"] == "added"
    assert second_diff["summary"][0]["label"] == "Added question q1"
    assert "Second?" in second_diff["summary"][0]["detail"]
    assert "questions/000002.json" in second_diff["stat"]
    assert "Second?" in second_diff["patch"]
    assert f"ep open {package_path} --ref {first['commit']}" in html
    assert '"is_current": true' in html


def test_survey_git_comments_are_versioned_and_rendered(tmp_path):
    package_path = tmp_path / "commented.survey.ep"
    survey = Survey([QuestionFreeText(question_name="q0", question_text="First?")])
    initial = survey.git.save(package_path, message="initial survey")

    loaded = Survey.git.load(package_path)
    added = loaded.git.comments.add(
        question_name="q0",
        path="question_text",
        body="This wording needs review.",
        author="Ada",
    )
    thread_id = added["thread"]["id"]
    replied = loaded.git.comments.reply(
        thread_id,
        body="Agreed, let's revise it.",
        author="Grace",
    )
    resolved = loaded.git.comments.resolve(thread_id)

    assert added["commit"]["commit"] != initial["commit"]
    assert replied["commit"]["commit"] != added["commit"]["commit"]
    assert resolved["commit"]["commit"] != replied["commit"]["commit"]
    comments = _package_json(package_path, "metadata/comments.json")
    thread = comments["threads"][0]
    assert thread["target"]["question_id"] == "000001"
    assert thread["target"]["question_name"] == "q0"
    assert thread["target"]["path"] == "question_text"
    assert thread["status"] == "resolved"
    assert [message["author"]["name"] for message in thread["messages"]] == [
        "Ada",
        "Grace",
    ]

    history = loaded.git.history()
    assert [entry["message"] for entry in history[:3]] == [
        f"Resolve comment {thread_id}",
        f"Reply to comment {thread_id}",
        "Add comment on q0 question_text",
    ]

    html = Survey.git.open(package_path).html()
    assert "Comments" in html
    assert 'id="drawer-content"' in html
    assert 'pre id="drawer-content"' not in html
    assert "drawer-comments" in html
    assert 'data-open-tab="comments"' in html
    assert "drawerOverviewHtml" in html
    assert "drawer-section-title" in html
    assert "commentThreadHtml" in html
    assert "This wording needs review." in html
    assert "Agreed, let&#039;s revise it." in html or "Agreed, let's revise it." in html
    assert '"open_comments": 0' in html


def test_survey_review_server_comment_flow(tmp_path):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from edsl.surveys.survey_review_server import create_review_app

    package_path = tmp_path / "review.survey.ep"
    Survey([QuestionFreeText(question_name="q0", question_text="First?")]).git.save(
        package_path,
        message="initial survey",
    )

    client = TestClient(create_review_app(package_path))
    snapshot = client.get("/api/survey")

    assert snapshot.status_code == 200
    assert snapshot.json()["questions"][0]["name"] == "q0"

    added = client.post(
        "/api/comments",
        json={
            "question_name": "q0",
            "path": "question_text",
            "body": "Review this wording.",
            "author": "Ada",
        },
    )

    assert added.status_code == 200
    thread = added.json()["result"]["thread"]
    assert thread["target"]["question_id"] == "000001"
    assert added.json()["snapshot"]["questions"][0]["comments"][0]["id"] == thread["id"]

    resolved = client.post(f"/api/comments/{thread['id']}/resolve")

    assert resolved.status_code == 200
    assert resolved.json()["result"]["thread"]["status"] == "resolved"
    history = Survey.git.load(package_path).git.history()
    assert history[0]["message"] == f"Resolve comment {thread['id']}"
    assert history[1]["message"] == "Add comment on q0 question_text"


def test_survey_git_package_html_questions_table_shows_logic(tmp_path):
    package_path = tmp_path / "logic.survey.ep"
    survey = Survey(
        [
            QuestionMultipleChoice(
                question_name="q0",
                question_text="Choose one.",
                question_options=["yes", "no"],
            ),
            QuestionMultipleChoice(
                question_name="q1",
                question_text="Choose from prior answer.",
                question_options=["{{ q0.answer }}", "other"],
            ),
            QuestionFreeText(question_name="q2", question_text="Why?"),
        ]
    )
    survey.add_skip_rule("q1", "{{ q0.answer }} == 'no'")
    survey.git.save(package_path)

    html = Survey.git.open(package_path).html()

    assert "logic" in html
    assert "if q0.answer is 'no': skip q1 -> q2" in html
    assert "before showing q1" in html
    assert '"source_q": 0' in html
    assert '"index": 0' in html
    assert '"name": "q0"' in html
    assert "pipes q0.answer" in html
    assert "question_options[0]" in html


def test_survey_git_package_html_normalizes_dynamic_question_options(tmp_path):
    package_path = tmp_path / "dynamic-options.survey.ep"
    survey = Survey(
        [
            QuestionMultipleChoice(
                question_name="q0",
                question_text="List choices.",
                question_options=["one", "two"],
            ),
            QuestionMultipleChoice(
                question_name="q1",
                question_text="Choose from the prior answer.",
                question_options="{{ q0.answer }}",
            ),
        ]
    )
    survey.git.save(package_path)

    html = Survey.git.open(package_path).html()
    data_json = html.split("const DATA = ", 1)[1].split(";\n", 1)[0]
    data = json.loads(data_json)

    assert data["questions"][1]["options"] == ["{{ q0.answer }}"]
    assert "const values = Array.isArray(options) ? options : [options];" in html
    assert "<tbody><tr>" in html
    assert "Choose from the prior answer." in html


def test_survey_git_loads_historical_commit_without_checkout(tmp_path):
    package_path = tmp_path / "survey.survey.ep"
    first_survey = Survey.example()
    first = first_survey.git.save(package_path, message="initial")

    second_survey = Survey.example().add_question(
        QuestionFreeText(question_name="extra", question_text="Extra?")
    )
    second = second_survey.git.save(package_path, message="updated")

    old = Survey.git.load(package_path, ref=first["commit"])
    current = Survey.git.load(package_path)

    assert old == first_survey
    assert current == second_survey
    assert current.git.commit == second["commit"]


def test_survey_git_mutation_save_cleans_stale_questions_and_round_trips(tmp_path):
    package_path = tmp_path / "survey.survey.ep"
    kept_question = QuestionFreeText(
        question_name="kept",
        question_text="Keep this question?",
    )
    first_survey = Survey(
        [
            QuestionFreeText(question_name="removed", question_text="Remove this?"),
            kept_question,
        ]
    )
    first = first_survey.git.save(package_path, message="initial survey")

    second_survey = Survey(
        [
            kept_question,
            QuestionFreeText(question_name="added", question_text="Add this?"),
        ]
    )
    second = second_survey.git.save(package_path, message="mutated survey")

    manifest = _package_json(package_path, "manifest.json")
    assert manifest["question_order"] == ["000002", "000003"]
    names = _package_names(package_path)
    assert "questions/000001.json" not in names
    assert "questions/000002.json" in names
    assert "questions/000003.json" in names
    assert Survey.git.load(package_path) == second_survey
    assert Survey.git.load(package_path, ref=first["commit"]) == first_survey
    assert second["commit"] != first["commit"]


def test_survey_git_question_edit_preserves_question_file_id(tmp_path):
    package_path = tmp_path / "edited.survey.ep"
    survey = Survey.example()
    first = survey.git.save(package_path, message="initial survey")

    survey.questions[0].question_text = "Do you enjoy school?"
    second = survey.git.save(message="clarify first question")

    manifest = _package_json(package_path, "manifest.json")
    edited_question = _package_json(package_path, "questions/000001.json")
    diff = survey.git.diff(first["commit"], second["commit"])

    assert manifest["question_order"] == ["000001", "000002", "000003"]
    assert edited_question["question_name"] == "q0"
    assert edited_question["question_text"] == "Do you enjoy school?"
    assert "questions/000001.json" in diff
    assert "questions/000004.json" not in diff
    assert "manifest.json" not in diff
    assert (
        Survey.git.load(package_path).questions[0].question_text
        == "Do you enjoy school?"
    )


def test_survey_git_question_name_rename_preserves_question_file_id(tmp_path):
    package_path = tmp_path / "renamed.survey.ep"
    survey = Survey.example()
    first = survey.git.save(package_path, message="initial survey")

    survey = survey.with_renamed_question("q0", "school_enjoyment")
    second = survey.git.save(package_path, message="rename first question")

    manifest = _package_json(package_path, "manifest.json")
    renamed_question = _package_json(package_path, "questions/000001.json")
    diff = survey.git.diff(first["commit"], second["commit"])

    assert manifest["question_order"] == ["000001", "000002", "000003"]
    assert renamed_question["question_name"] == "school_enjoyment"
    assert "questions/000001.json" in diff
    assert "questions/000004.json" not in diff
    assert "rename from" not in diff


def test_survey_git_archive_excludes_transient_git_pack_files(tmp_path):
    package_path = tmp_path / "survey.survey.ep"
    survey = Survey.example()
    survey.git.save(package_path, message="initial survey")

    pack_dir = survey.git.worktree_path / ".git" / "objects" / "pack"
    pack_dir.mkdir(parents=True, exist_ok=True)
    transient_pack_file = pack_dir / "tmp_pack_test"
    transient_pack_file.write_text("git pack in progress", encoding="utf-8")

    survey.git.save(message="unchanged survey")

    assert ".git/objects/pack/tmp_pack_test" not in _package_names(package_path)


def test_survey_git_public_edits_round_trip_from_bound_package(tmp_path):
    package_path = tmp_path / "editable.survey.ep"
    survey = Survey(
        [
            QuestionFreeText(question_name="q0", question_text="First?"),
            QuestionFreeText(question_name="q1", question_text="Second?"),
            QuestionFreeText(question_name="q2", question_text="Third?"),
        ]
    )
    first = survey.git.save(package_path, message="initial survey")

    survey.move_question("q2", 0)
    survey.delete_question("q0")
    survey.add_question(
        QuestionFreeText(question_name="q3", question_text="Inserted?"),
        index=1,
    )
    second = survey.git.save(message="edited survey")

    manifest = _package_json(package_path, "manifest.json")
    assert survey.question_names == ["q2", "q3", "q1"]
    assert manifest["question_order"] == ["000003", "000004", "000002"]
    names = _package_names(package_path)
    assert "questions/000001.json" not in names
    assert "questions/000002.json" in names
    assert "questions/000003.json" in names
    assert "questions/000004.json" in names
    assert Survey.git.load(package_path) == survey
    assert Survey.git.load(package_path, ref=first["commit"]).question_names == [
        "q0",
        "q1",
        "q2",
    ]
    assert second["commit"] != first["commit"]


def test_survey_git_metadata_edits_round_trip(tmp_path):
    package_path = tmp_path / "metadata.survey.ep"
    survey = Survey(
        [
            QuestionMultipleChoice(
                question_name="q0",
                question_text="Choose one.",
                question_options=["yes", "no", "maybe"],
            ),
            QuestionFreeText(question_name="q1", question_text="Why?"),
            QuestionFreeText(question_name="q2", question_text="Anything else?"),
        ],
        name="metadata survey",
        questions_to_randomize=["q0"],
        options_to_pin={"q0": ["yes"]},
    )
    survey.add_targeted_memory("q2", "q0")
    survey.add_skip_rule("q1", "{{ q0.answer }} == 'no'")
    survey.add_question_group("q0", "q0", "intro")
    first = survey.git.save(package_path, message="metadata survey")

    loaded = Survey.git.load(package_path)

    assert loaded == survey
    assert loaded.to_dict(add_edsl_version=False) == survey.to_dict(
        add_edsl_version=False
    )
    assert _package_json(package_path, "metadata/name.json") == "metadata survey"
    assert _package_json(package_path, "metadata/questions_to_randomize.json") == ["q0"]
    assert _package_json(package_path, "metadata/options_to_pin.json") == {
        "q0": ["yes"]
    }
    assert _package_json(package_path, "metadata/question_groups.json") == {
        "intro": [0, 0]
    }
    assert loaded.memory_plan.to_dict(add_edsl_version=False) == (
        survey.memory_plan.to_dict(add_edsl_version=False)
    )
    assert loaded.rule_collection.to_dict(add_edsl_version=False) == (
        survey.rule_collection.to_dict(add_edsl_version=False)
    )

    survey.name = None
    survey.questions_to_randomize = []
    survey.options_to_pin = {}
    survey.question_groups = {}
    second = survey.git.save(message="remove optional metadata")

    names = _package_names(package_path)
    assert "metadata/name.json" not in names
    assert "metadata/questions_to_randomize.json" not in names
    assert "metadata/options_to_pin.json" not in names
    assert Survey.git.load(package_path) == survey
    assert Survey.git.load(package_path, ref=first["commit"]) == loaded
    assert second["commit"] != first["commit"]


def test_survey_git_complex_metadata_edit_restore_exact_dict_round_trip(tmp_path):
    package_path = tmp_path / "complex.survey.ep"
    survey = Survey(
        [
            QuestionMultipleChoice(
                question_name="q0",
                question_text="Choose one.",
                question_options=["yes", "no", "maybe"],
            ),
            QuestionFreeText(question_name="q1", question_text="Why?"),
            QuestionFreeText(question_name="q2", question_text="Explain more."),
            QuestionFreeText(question_name="q3", question_text="Final note."),
        ],
        name="complex survey",
        questions_to_randomize=["q0"],
        options_to_pin={"q0": ["yes"]},
    )
    survey.add_targeted_memory("q2", "q0")
    survey.add_memory_collection("q3", ["q0", "q1"])
    survey.add_skip_rule("q1", "{{ q0.answer }} == 'no'")
    survey.add_stop_rule("q3", "{{ q3.answer }} == 'stop'")
    survey.add_question_group("q0", "q0", "intro")
    first_dict = deepcopy(survey.to_dict(add_edsl_version=False))
    first = survey.git.save(package_path, message="complex initial")

    survey.delete_question("q1")
    survey.add_question(
        QuestionFreeText(question_name="q4", question_text="Inserted after edit."),
        index=1,
    )
    survey.add_targeted_memory("q4", "q0")
    survey.question_groups = {"intro": (0, 0), "inserted": (1, 1)}
    second_dict = deepcopy(survey.to_dict(add_edsl_version=False))
    second = survey.git.save(message="complex edited")

    loaded_current = Survey.git.load(package_path)
    loaded_old = Survey.git.load(package_path, ref=first["commit"])

    assert loaded_current.to_dict(add_edsl_version=False) == second_dict
    assert loaded_old.to_dict(add_edsl_version=False) == first_dict
    restore_info = loaded_current.git.restore(first["commit"])
    assert restore_info["commit"] == first["commit"]
    assert loaded_current.to_dict(add_edsl_version=False) == first_dict
    assert second["commit"] != first["commit"]


def test_survey_git_branch_tag_restore(tmp_path):
    package_path = tmp_path / "survey.survey.ep"
    survey = Survey.example()
    first = survey.git.save(package_path, message="main")
    tag_info = survey.git.tag("baseline", message="baseline survey")

    assert tag_info["commit"] == first["commit"]
    assert survey.git.tags() == ["baseline"]

    survey.git.branch("experiment")
    survey.git.switch("experiment")
    updated = Survey.example().add_question(
        QuestionFreeText(question_name="extra", question_text="Extra?")
    )
    updated.git.save(package_path, message="experiment")

    restore_info = updated.git.restore("baseline")

    assert restore_info["commit"] == first["commit"]
    assert updated == survey
    assert (
        subprocess.check_output(
            ["git", "-C", str(updated.git.worktree_path), "branch", "--show-current"],
            text=True,
        ).strip()
        == "experiment"
    )


def test_survey_git_merge_refreshes_object_and_repackages_archive(tmp_path):
    package_path = tmp_path / "merge.survey.ep"
    survey = Survey(
        [QuestionFreeText(question_name="q0", question_text="First?")]
    )
    initial = survey.git.save(package_path, message="initial survey")

    survey.git.branch("short-form")
    survey.git.switch("short-form")
    survey.add_question(
        QuestionFreeText(question_name="q1", question_text="Second?")
    )
    branch_commit = survey.git.save(message="add second question")

    survey.git.switch("main")
    merge_info = survey.git.merge(
        "short-form",
        message="Merge short-form survey",
        no_ff=True,
    )

    assert merge_info["status"] == "ok"
    assert merge_info["branch"] == "main"
    assert merge_info["merged_ref"] == "short-form"
    assert merge_info["fast_forward"] is False
    assert merge_info["conflicts"] == []
    assert merge_info["conflict_contents"] == {}
    assert merge_info["aborted"] is False
    assert "manifest.json" in merge_info["changed"]
    assert "questions/000002.json" in merge_info["changed"]
    assert merge_info["commit"] not in {
        initial["commit"],
        branch_commit["commit"],
    }
    assert survey.question_names == ["q0", "q1"]
    assert Survey.git.load(package_path).question_names == ["q0", "q1"]

    parent_line = subprocess.check_output(
        [
            "git",
            "-C",
            str(survey.git.worktree_path),
            "rev-list",
            "--parents",
            "-n",
            "1",
            "HEAD",
        ],
        text=True,
    ).strip()
    assert len(parent_line.split()) == 3


def test_survey_git_merge_conflict_aborts_and_preserves_current_survey(tmp_path):
    package_path = tmp_path / "conflict.survey.ep"
    survey = Survey(
        [QuestionFreeText(question_name="q0", question_text="Original wording")]
    )
    survey.git.save(package_path, message="initial survey")

    survey.git.branch("alternative")
    survey.git.switch("alternative")
    survey.questions[0].question_text = "Alternative wording"
    survey.git.save(message="edit wording on alternative")

    survey.git.switch("main")
    survey.questions[0].question_text = "Main wording"
    main_commit = survey.git.save(message="edit wording on main")

    merge_info = survey.git.merge("alternative", no_ff=True)

    assert merge_info == {
        "status": "conflict",
        "path": str(package_path),
        "commit": main_commit["commit"],
        "branch": "main",
        "merged_ref": "alternative",
        "fast_forward": False,
        "changed": [],
        "conflicts": ["questions/000001.json"],
        "conflict_contents": {
            "questions/000001.json": (
                "{\n"
                '  "question_name": "q0",\n'
                "<<<<<<< HEAD\n"
                '  "question_text": "Main wording",\n'
                "=======\n"
                '  "question_text": "Alternative wording",\n'
                ">>>>>>> alternative\n"
                '  "question_type": "free_text"\n'
                "}\n"
            )
        },
        "aborted": True,
        "message": "merge of alternative aborted due to conflicts",
    }
    assert survey.git.status()["clean"] is True
    assert survey.git.commit == main_commit["commit"]
    assert survey.questions[0].question_text == "Main wording"
    assert (
        Survey.git.load(package_path).questions[0].question_text
        == "Main wording"
    )


def test_survey_git_push_and_pull_with_remote(tmp_path):
    remote_path = tmp_path / "remote.git"
    first_path = tmp_path / "first.survey.ep"
    second_path = tmp_path / "second.survey.ep"
    subprocess.run(["git", "init", "--bare", str(remote_path)], check=True)

    first = Survey.example()
    first.git.save(first_path, message="initial survey")
    first.git.remote_add("origin", str(remote_path))
    push_info = first.git.push()

    assert push_info["status"] == "ok"
    assert push_info["remote"] == "origin"

    second = Survey.git.clone(str(remote_path), path=second_path)
    assert second == first

    updated = Survey.example().add_question(
        QuestionFreeText(question_name="extra", question_text="Extra?")
    )
    updated.git.save(first_path, message="updated survey")
    updated.git.push()

    pull_info = second.git.pull()

    assert pull_info["status"] == "ok"
    assert second == updated


def test_survey_html_overview_receives_the_interview_guide(tmp_path):
    from edsl.questions.question_interview import QuestionInterview

    guide = "Ask about the trip.\nThen ask about <cost>."
    survey = Survey([
        QuestionInterview(
            question_name="trip", question_text="Describe your last trip.",
            interview_guide=guide, max_turns=4,
        ),
        QuestionFreeText(question_name="end", question_text="Anything else?"),
    ])
    path = tmp_path / "trip.ep"
    survey.git.save(path)

    html_path = tmp_path / "survey.html"
    Survey.git.open(path).html(filename=str(html_path))
    html = html_path.read_text(encoding="utf-8")

    # The drawer renders from the embedded DATA; check the values it receives.
    start = html.index("const DATA = ") + len("const DATA = ")
    data, _ = json.JSONDecoder().raw_decode(html, start)
    trip, end = data["questions"]
    assert (trip["type"], trip["raw"]["interview_guide"], trip["raw"]["max_turns"]) == (
        "interview", guide, 4,
    )
    assert "interview_guide" not in end["raw"] and "max_turns" not in end["raw"]
    assert 'question.type === "interview" && question.raw?.interview_guide' in html
    assert '<div class="drawer-guide">${escapeHtml(question.raw.interview_guide)}</div>' in html
    assert "<span>Max turns</span><strong>${escapeHtml(question.raw.max_turns)}</strong>" in html


def test_large_survey_load_batches_questions_and_metadata(tmp_path, monkeypatch):
    path = tmp_path / "many.ep"
    survey = Survey([
        QuestionFreeText(question_name=f"q{i}", question_text=f"訪問 {i}\nline 2")
        for i in range(135)
    ])
    survey.git.save(path, sync_coop=False)
    commands = []
    run = subprocess.run

    def count_git(command, *args, **kwargs):
        if command[0] == "git":
            commands.append(command)
        return run(command, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", count_git)
    assert Survey.git.load(path, sync_coop=False) == survey
    assert sum("--batch" in command for command in commands) == 4
    assert len(commands) < 20


@pytest.mark.parametrize("broken", ["questions/000001.json", "metadata/name.json"])
def test_batch_load_rejects_missing_question_or_corrupt_metadata(tmp_path, broken):
    from edsl.base.git_package import commit_paths, pack_package_archive

    path = tmp_path / "broken.ep"
    survey = Survey.example()
    survey.git.save(path, sync_coop=False)
    repo = survey.git.worktree_path
    if broken.startswith("questions"):
        (repo / broken).unlink()
        error = SurveyGitError
    else:
        (repo / broken).write_text("{oops")
        error = json.JSONDecodeError
    commit_paths(repo, ".", message="Break package")
    pack_package_archive(repo, path, package_suffix=".ep")
    with pytest.raises(error):
        Survey.git.load(path, sync_coop=False)
