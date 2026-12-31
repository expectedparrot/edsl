"""Distinguish answer positions, response codes and graded choices after a shuffle."""

from copy import deepcopy
import json

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_peer_orders import source, shuffled_source
from tests.test_cli_qsf import invoke


def design(quiz):
    data = shuffled_source(True) if quiz else source()
    if quiz:
        data["SurveyElements"][-2]["Payload"][0]["Options"]["Randomization"] = {
            "EvenPresentation": False, "Advanced": {"QuestionsPerPage": 0},
        }
    for i, element in enumerate(data["SurveyElements"][:-2]):
        q = element["Payload"]
        if quiz:
            q["GradingData"][0]["ChoiceID"] = str(i % 3 + 1)
        elif i in (1, 3):
            q["RecodeValues"] = {str(j): str(6 - j) for j in range(1, 6)}
    return data


@pytest.mark.parametrize("quiz", [False, True])
def test_order_and_scoring_are_independent(quiz, tmp_path):
    data = design(quiz)
    original = deepcopy(data)
    key = data["SurveyElements"][0]["PrimaryAttribute"]
    report = import_qsf(data)
    info = report.inferred_option_orders[key]
    assert report.choice_layouts[key]["randomization"] is None
    assert info["randomization"] == {"Type": "All" if quiz else "None"}
    assert info["witnesses"] == report.order_evidence[key]["witnesses"]
    assert not report.proposed_choice_layouts
    assert any(d.feature == "InferredOptionOrder" and d.source_id == key for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    assert len({tuple(survey.draw_question_plan(order_seed=i)["order"]) for i in range(16)}) > 1
    if quiz:
        assert set(survey.questions_to_randomize) == {f"g0_{j}" for j in range(6)}
        name = "g0_0"
        correct = {"choice_id": "1", "recode": "1", "grades": {"SC_group": "1"}}
        assert report.encode_scored_choices({name: "Red", "other": 2}) == {name: correct}
        assert report.encode_scored_choices({name: "Blue"})[name]["grades"] == {}
        report.encode_scored_choices({name: "Red"})[name]["grades"].clear()
        assert report.choice_scoring[name]["Red"] == correct
    else:
        assert not survey.questions_to_randomize
        name = "item0_1"
        first = survey[name].question_options[0]
        assert report.encode_scored_choices({name: first})[name] == {
            "choice_id": "1", "recode": "5", "grades": {}
        }
    assert report.encode_scored_choices({name: None}) == {name: None}
    with pytest.raises(ValueError, match="Unknown answer"):
        report.encode_scored_choices({name: 1})
    for kind in ("None", "All"):
        layout = {key: dict(choice_ids=info["choice_ids"], randomization={"Type": kind})}
        confirmed = import_qsf(data, choice_layouts=layout)
        assert confirmed.choice_scoring == report.choice_scoring
        assert not confirmed.inferred_option_orders
        target, = next(row["edsl_names"] for row in confirmed.questions if row["qid"] == key)
        assert (target in (confirmed.survey.questions_to_randomize or [])) == (kind == "All")
    assert data == original

    path = tmp_path / "source.qsf"
    path.write_text(json.dumps(data))
    result, receipt = invoke(path, tmp_path / "draft.json")
    assert result.exit_code == 0, result.output
    assert receipt["data"]["inferred_option_orders"] == report.inferred_option_orders
    assert any(w["code"] == "QSF_INFERRED_OPTION_ORDER" for w in receipt["warnings"])
    local = json.loads((tmp_path / "draft.json.qsf-report.json").read_text())
    assert local["choice_scoring"] == report.choice_scoring
    assert "choice_scoring" not in receipt["data"]
    for part in ("survey", "humanize_schema"):
        assert "SC_group" not in json.dumps(local[part])
    out = tmp_path / "strict.ep"
    result, _ = invoke(path, out, "--strict")
    assert result.exit_code and not out.exists()


@pytest.mark.parametrize("change", [
    "one_position", "different_grade", "score", "choice", "script", "loop", "page_sample", "no_shuffle",
    "validation", "other_order", "missing_control", "reversal", "hidden", "fixed", "ungraded",
])
def test_no_quiz_inference_for_conflicts(change):
    data = design(True)
    items = data["SurveyElements"]
    first, other = [e["Payload"] for e in items[:2]]
    if change == "one_position":
        for item in items[:-2]:
            item["Payload"]["GradingData"][0]["ChoiceID"] = "1"
    if change == "different_grade":
        other["GradingData"][0]["Grades"] = {"other": "1"}
    if change == "score":
        other["GradingData"][0]["Grades"]["SC_group"] = "0"
    if change == "choice":
        other["Choices"]["1"]["Display"] = "Option 1"
    if change == "script":
        other["QuestionJS"] = "custom()"
    if change == "loop":
        items[-2]["Payload"][0]["Options"]["Looping"] = "Static"
    if change == "page_sample":
        items[-2]["Payload"][0]["Options"]["Randomization"] = {"EvenPresentation": True}
    if change == "no_shuffle":
        del items[-2]["Payload"][0]["Options"]["Randomization"]
    if change == "validation":
        other["Validation"] = {"Settings": {"ForceResponse": "ON"}}
    if change == "other_order":
        other["ChoiceOrder"].reverse()
    if change == "missing_control":
        items[7]["Payload"].pop("Randomization")
    if change == "reversal":
        first["Randomization"]["ConsistentScaleReversal"] = True
    if change == "hidden":
        first["Randomization"]["Advanced"] = {"Undisplayed": ["1"]}
    if change == "fixed":
        other["Randomization"] = {"Type": "None"}
    if change == "ungraded":
        other["GradingData"] = []
    assert not import_qsf(data).inferred_option_orders


def test_scales_need_both_directions_and_keep_repeated_recodes():
    data = design(False)
    extra = data["SurveyElements"][0]["Payload"]
    extra["RecodeValues"] = {str(i): str(int(i == 1)) for i in range(1, 6)}
    report = import_qsf(data)
    assert report.inferred_option_orders
    assert [v["recode"] for v in report.choice_scoring["item0_0"].values()] == ["1", "0", "0", "0", "0"]
    del data["SurveyElements"][1]["Payload"]["RecodeValues"]
    proposal = import_qsf(data)
    assert not proposal.inferred_option_orders and proposal.proposed_choice_layouts
