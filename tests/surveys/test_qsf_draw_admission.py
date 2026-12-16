"""An unplaced question cannot admit a branch of a randomizer."""

from copy import deepcopy

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_constant_branches import displayed, gated, literal, run


def matrix_gate():
    test = dict(displayed("QID98"), ChoiceLocator="q://QID98/SelectedAnswerRecode/4",
                LeftOperand="q://QID98/ChoiceDisplayed/4")
    data = gated(test)
    elements = data["SurveyElements"]
    elements[-2]["Payload"].append({
        "ID": "BL_old", "Type": "Trash",
        "BlockElements": [{"Type": "Question", "QuestionID": "QID98"}],
    })
    elements.insert(0, {
        "Element": "SQ", "PrimaryAttribute": "QID98",
        "Payload": {
            "QuestionID": "QID98", "DataExportTag": "prior", "QuestionType": "Matrix",
            "Selector": "Likert", "SubSelector": "SingleAnswer", "QuestionText": "Review",
            "Choices": {"4": {"Display": "First"}}, "ChoiceOrder": [4],
            "Answers": {"1": {"Display": "Yes"}, "2": {"Display": "No"}}, "AnswerOrder": [1, 2],
        },
    })
    return data


def test_empty_pool_keeps_the_alternatives_without_reserving():
    data = matrix_gate()
    before = deepcopy(data)
    report = import_qsf(data, allocation_scope="study", include_archived_questions=True)
    assert data == before
    assert report.archived_questions.survey.question_names == ["prior"]
    assert len(report.inactive_branch_sources) == 3
    assert {d.source_id for d in report.diagnostics if d.feature == "InactiveAdmission"} == {
        "FL_gate_0", "FL_gate_1", "FL_gate_2"
    }
    plan, = report.assignments
    assert len(plan["alternatives"]) == 3
    row, = run(Survey.from_dict(report.survey.to_dict()), ["empty"])
    assert all(row.answer.get(name) is None for name in report.survey.question_names)


def test_mixed_pool_and_or_alternative_share_only_live_reservations():
    data = gated(displayed("QID99"))
    arms = data["SurveyElements"][-1]["Payload"]["Flow"][0]["Flow"]
    arms[1]["BranchLogic"]["0"]["1"] = dict(literal("True"), Conjunction="Or")
    arms[2] = arms[2]["Flow"][0]
    report = import_qsf(data, allocation_scope="study")
    assert {r["flow_id"] for r in report.inactive_branch_sources} == {"FL_gate_0", "FL_gate_1"}
    plan, = report.assignments
    rows = run(report.survey, ["a", "b", "c", "d"])
    assert sorted(r.answer[plan["question"]] for r in rows) == ["1", "1", "2", "2"]
    assert all(r.answer.get("a1") is None for r in rows)


@pytest.mark.parametrize("case", ["different_row", "hidden", "negative", "library", "unknown_row", "different_qid"])
def test_ambiguous_source_remains_under_review(case):
    data = matrix_gate()
    elements = data["SurveyElements"]
    arms = elements[-1]["Payload"]["Flow"][0]["Flow"]
    if case == "library":
        elements[-2]["Payload"][0]["ReferencedBlockID"] = "BL_external"
    if case == "unknown_row":
        elements[0]["Payload"]["Choices"] = {}
    for arm in arms:
        test = arm["BranchLogic"]["0"]["0"]
        if case == "different_row":
            test["LeftOperand"] = "q://QID98/ChoiceDisplayed/3"
        if case == "hidden":
            test["_HiddenExpression"] = True
        if case == "negative":
            test["Operator"] = "NotDisplayed"
        if case == "different_qid":
            test["QuestionIDFromLocator"] = "QID1"
    report = import_qsf(data, allocation_scope="study")
    assert not report.inactive_branch_sources
    assert any(d.feature == "Randomizer" for d in report.diagnostics)
