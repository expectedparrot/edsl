"""Repeat only a reached, submitted choice and preserve its picture on each visit."""

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument, randomizer
from tests.surveys.test_qsf_picture_options import pictures
from tests.surveys.test_qsf_stratified_allocation import branch


def attempts():
    data = instrument([("start", "left", "right"), ("other",), ("after",), ("end",)])
    elements = data["SurveyElements"]
    for e in elements[:3]:
        e["Payload"].update(
            QuestionType="MC", Selector="SAVR", ChoiceOrder=["1", "2"],
            Choices={"1": {"Display": "A"}, "2": {"Display": "B"}},
        )
    for i in (1, 2):
        condition = branch("QIDstart", i, [], "")["BranchLogic"]
        elements[i]["Payload"]["InPageDisplayLogic"] = dict(condition, inPage=True)
    elements[-2]["Payload"][0]["BlockElements"].insert(1, {"Type": "Page Break"})
    flow = elements[-1]["Payload"]["Flow"]
    first, other, after, end = flow
    flow[:] = [randomizer([first, other], SubSet=1)]
    for i in range(3):
        retry = branch("QIDleft", 2, [dict(first, FlowID=f"attempt_{i}")], f"retry_{i}")
        right = branch("QIDright", 2, [], "")["BranchLogic"]["0"]["0"]
        retry["BranchLogic"]["0"]["1"] = dict(right, Conjuction="Or")
        flow.append(retry)
    flow.extend([after, end])
    logic = branch("QIDstart", 1, [], "")["BranchLogic"]
    logic["0"]["0"].update(Operator="Displayed", LeftOperand="q://QIDstart/ChoiceDisplayed/1")
    elements[4]["Payload"]["DisplayLogic"] = logic
    return data


def test_reached_attempt_and_visible_answer_control_the_next_visit():
    report = import_qsf(attempts())
    assert not report.diagnostics
    survey = Survey.from_dict(report.survey.to_dict())
    answers = dict(qsf_draw_1=0.1, start="A", left="B", start_2="B", right_2="B",
                   start_3="A", left_3="B", right_3="B")
    assert survey.next_question("left_3", answers).question_name == "start_4"
    # Stale responses on the hidden side and subsequent attempts cannot restart the series.
    answers["left_3"] = "A"
    assert survey.next_question("left_3", answers).question_name == "after"
    answers["right_2"] = "A"
    assert survey.next_question("right_2", answers).question_name == "after"
    answers["qsf_draw_1"] = 0.8
    assert survey.next_question("other", answers).question_name == "end"


@pytest.mark.parametrize("fault", ["changed", "negative", "interrupted", "mismatch"])
def test_ambiguous_retries_stay_under_review(fault):
    data = attempts()
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    test = flow[2]["BranchLogic"]["0"]["0"]
    if fault == "changed":
        test["ChoiceLocator"] = "q://QIDleft/SelectableChoice/1"
    if fault == "negative":
        test["Operator"] = "NotSelected"
    if fault == "interrupted":
        flow.insert(2, flow.pop(-2))
    if fault == "mismatch":
        test["QuestionIDFromLocator"] = "QIDother"
    report = import_qsf(data)
    assert any(d.feature == "BranchLogic" and d.source_id == "retry_1" for d in report.diagnostics)


def test_pipe_selected_images_preserves_repeated_files_and_blank(tmp_path):
    data, files = pictures(tmp_path)
    question, source, block, _ = data["SurveyElements"]
    del block["Payload"][0]["BlockElements"][0]["SkipLogic"]
    image = '<img src="https://school.qualtrics.com/CP/Graphic.php?IM=IM_a" />'
    source["Payload"]["Choices"]["7"]["Display"] = image + "&nbsp;" + image
    question["Payload"]["QuestionText"] = "Selected ${q://QID1/ChoiceGroup/SelectedChoices}"
    report = import_qsf(data, graphics=files)
    assert not report.diagnostics
    survey = Survey.from_dict(report.survey.to_dict())
    for key, expected in (("choice_7", "![](A) ![](A)"), ("choice_3", "![](B)"), (None, "")):
        rendered = survey["feedback"].render({
            "scenario": {"qsf_graphic_IM_a": "A", "qsf_graphic_IM_b": "B"},
            "consent": {"answer": key},
        })
        assert rendered.question_text.strip() == ("Selected " + expected).strip()
