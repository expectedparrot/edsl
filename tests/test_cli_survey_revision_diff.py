import json

from click.testing import CliRunner

from edsl import QuestionFreeText, QuestionLinearScale, Survey
from edsl.__main__ import app
from edsl.surveys.revision_diff import survey_changes
from edsl.surveys.survey_html_renderer import _survey_diff_summary


def invoke(*args, code=0):
    reply = CliRunner().invoke(app, ["surveys", "diff", *map(str, args)])
    assert reply.exit_code == code, reply.output
    return json.loads(reply.output)


def test_history_includes_experimental_policies_in_cli_and_viewer(tmp_path):
    survey = Survey(
        [
            QuestionFreeText(question_name=n, question_text="Thoughts?")
            for n in ("a", "b", "c")
        ]
        + [
            QuestionLinearScale(
                question_name="sat",
                question_text="Rate this.",
                question_options=[1, 2, 3],
            )
        ]
    )
    path = tmp_path / "station review.ep"
    survey.sample_questions(["a", "b", "c"], 2)
    first = survey.git.save(path)
    survey.sample_questions(["a", "b", "c"], 1, ["a"])
    survey.randomize_scale_direction("sat")
    last = survey.git.save(path)
    before = path.read_bytes()
    import shlex

    history = CliRunner().invoke(app, ["log", "-n", "1", str(path)])
    assert shlex.split(json.loads(history.output)["data"]["compare_latest"]) == [
        "ep",
        "surveys",
        "diff",
        str(path),
    ]
    data = invoke(path)["data"]
    assert (
        data["before"]["commit"] == first["commit"]
        and data["after"]["commit"] == last["commit"]
    )
    changes = {item["name"]: item for item in data["changes"]}
    assert set(changes) == {"question_sampling", "scale_direction_randomization"}
    assert changes["question_sampling"]["before"]["sample_size"] == 2
    assert changes["question_sampling"]["after"]["required_questions"] == ["a"]
    assignment = changes["question_sampling"]["assignment_before_routing"]
    assert assignment["before"]["additional_slots"] == 2
    assert assignment["after"] == {
        "total_from_eligible_questions": 1,
        "required_within_total": ["a"],
        "additional_slots": 0,
        "additional_candidates": [],
        "never_sampled": ["b", "c"],
    }
    assert "before" not in changes["scale_direction_randomization"]
    html = _survey_diff_summary(survey.git.worktree_path, "HEAD^", "HEAD")
    assert {item["label"] for item in html} == {
        "Changed scale direction randomization",
        "Changed question sampling",
    }
    assert path.read_bytes() == before


def test_compare_independent_packages_and_select_ref(tmp_path):
    a, b = tmp_path / "one.ep", tmp_path / "two.ep"
    first = Survey([QuestionFreeText(question_name="q", question_text="Why?")])
    first.git.save(a, message="Original")
    first.git.save(b, message="Independent archive")
    assert invoke(a, b)["data"]["changed"] is False
    Survey([QuestionFreeText(question_name="q", question_text="When?")]).git.save(b)
    (field,) = invoke(a, b)["data"]["changes"]
    assert field["fields"]["question_text"] == {"before": "Why?", "after": "When?"}
    assert not invoke(a, b, "--to-ref", "HEAD^")["data"]["changed"]
    assert invoke(a, code=5)["error"]["code"] == "SURVEY_DIFF_ERROR"
    assert (
        invoke(b, "--to-ref", "absent", code=5)["error"]["code"] == "SURVEY_DIFF_ERROR"
    )


def test_insertions_reordering_instructions_and_new_settings_are_detected():
    q = lambda name: {"question_name": name, "question_text": name}
    ins = {"edsl_class_name": "Instruction", "name": "brief", "text": "First"}
    old = {"questions": [q("a"), ins, q("b")], "future_policy": {"keep": False}}
    new = {
        "questions": [q("b"), {**ins, "text": "Second"}, q("c"), q("a")],
        "future_policy": {"keep": 0},
    }
    changes = survey_changes(old, new)
    assert [c["kind"] for c in changes] == ["added", "changed", "reordered", "changed"]
    assert changes[0]["position"] == 3
    assert changes[1]["element"] == "instruction"
    assert changes[1]["fields"] == {"text": {"before": "First", "after": "Second"}}
    assert changes[2]["after"] == ["b", "brief", "c", "a"]
    assert changes[3]["name"] == "future_policy"


def test_preserves_real_recall_changes_and_divergent_cached_text():
    q = {"question_name": "q", "question_text": "Why?"}
    original = {
        "questions": [q],
        "memory_plan": {"survey_question_texts": ["Why?"], "data": {}},
    }
    changed = {
        "questions": [q],
        "memory_plan": {
            "survey_question_texts": ["Older wording"],
            "data": {"follow": {"prior_questions": ["q"]}},
        },
    }
    (change,) = survey_changes(original, changed)
    assert change["name"] == "memory_plan"
    assert change["before"] == original["memory_plan"]
    assert change["after"] == changed["memory_plan"]


def test_missing_mirrored_wording_is_still_a_definition_change():
    original = {
        "questions": [{"question_name": "q", "question_text": "Why?"}],
        "memory_plan": {"survey_question_texts": ["Why?"], "data": {}},
    }
    (change,) = survey_changes(original, {**original, "memory_plan": {"data": {}}})
    assert (
        change["name"] == "memory_plan" and "survey_question_texts" in change["before"]
    )
    assert "survey_question_texts" not in change["after"]


def test_many_candidates_compare_against_same_master(tmp_path):
    paths = [tmp_path / (name + ".ep") for name in ("master", "first", "second", "same")]
    for path, word in zip(paths, ["Original", "First", "Second", "Original"]):
        Survey([QuestionFreeText(question_name="topic", question_text=word)]).git.save(
            path, sync_coop=False
        )
    batch = invoke(*paths)["data"]
    assert batch["before"]["path"] == str(paths[0]) and batch["changed"]
    assert [c["after"]["path"] for c in batch["comparisons"]] == list(map(str, paths[1:]))
    for path, comparison in zip(paths[1:], batch["comparisons"]):
        pair = invoke(paths[0], path)["data"]
        assert pair == {"before": batch["before"], **comparison}
    assert batch["comparisons"][-1]["changes"] == []
    assert not invoke(paths[0], paths[0], paths[-1])["data"]["changed"]
    bad = tmp_path / "unreadable.ep"
    bad.write_bytes(b"invalid archive")
    failure = invoke(paths[0], paths[1], bad, code=5)
    assert str(bad) in failure["error"]["message"] and "data" not in failure
