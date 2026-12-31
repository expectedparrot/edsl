"""Comparisons between submitted answers and independent writes in one step."""

import json

import pytest
from click.testing import CliRunner

from edsl import Survey
from edsl.__main__ import app
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_entry_conditions import source
from tests.surveys.test_qsf_native_randomization import instrument
from tests.surveys.test_qsf_scored_fields import score_source


def pair(operator, *, display=False):
    groups = [["1"], ["2", "matched", "everyone"]] if display else [["1"], ["2"], ["matched"], ["everyone"]]
    data = instrument(groups)
    elements = data["SurveyElements"]
    sample = source(operator, "${q://QID2/ChoiceTextEntryValue}", numeric=True)["SurveyElements"]
    for row, name in zip(elements, ("left", "right")):
        row["Payload"].update(DataExportTag=name, Validation=sample[0]["Payload"]["Validation"])
    branch = sample[-1]["Payload"]["Flow"][1]
    logic = branch["BranchLogic"]
    locator = "q://QID1/ChoiceTextEntryValue"
    logic["0"]["0"].update(QuestionID="QID1", ChoiceLocator=locator, LeftOperand=locator)
    if display:
        elements[2]["Payload"]["DisplayLogic"] = logic
    else:
        flow = elements[-1]["Payload"]["Flow"]
        branch["Flow"], flow[2] = [flow[2]], branch
    return data


@pytest.mark.parametrize("operator, expected", [
    ("LessThan", [True, False, False]), ("LessThanOrEqual", [True, True, False]),
    ("GreaterThan", [False, False, True]), ("GreaterThanOrEqual", [False, True, True]),
    ("EqualTo", [False, True, False]), ("NotEqualTo", [True, False, True]),
])
@pytest.mark.parametrize("display", [True, False])
def test_compare_submitted_numbers(operator, expected, display):
    report = import_qsf(pair(operator, display=display))
    assert not [d for d in report.diagnostics if d.feature in ("DisplayLogic", "Page", "BranchLogic")]
    survey = Survey.from_dict(report.survey.to_dict())
    rules = survey.rule_collection
    index = survey.question_name_to_index["matched"]
    for left, show in zip([0, 1.25, 2], expected):
        answers = {"left.answer": left, "right.answer": 1.25}
        assert bool(rules.skip_question_before_running(index, answers)) != show
    for value in (None, False, "1", ""):
        for side in ("left", "right"):
            answers = {"left.answer": 0, "right.answer": 0}
            answers[side + ".answer"] = value
            assert rules.skip_question_before_running(index, answers)
            del answers[side + ".answer"]
            assert rules.skip_question_before_running(index, answers)


@pytest.mark.parametrize("case", ["future", "text", "unknown", "wrong_row"])
def test_bad_operands_require_review(case):
    data = pair("EqualTo")
    elements = data["SurveyElements"]
    flow = elements[-1]["Payload"]["Flow"]
    test = flow[2]["BranchLogic"]["0"]["0"]
    if case == "future":
        flow[1], flow[2] = flow[2], flow[1]
    elif case == "text":
        del elements[1]["Payload"]["Validation"]
    elif case == "unknown":
        test["RightOperand"] = "${q://QID99/ChoiceTextEntryValue}"
    else:
        test["RightOperand"] = "${q://QID2/ChoiceNumericEntryValue/1}"
    assert any(d.feature == "BranchLogic" for d in import_qsf(data).diagnostics)


def mixed():
    data = score_source()
    rows = data["SurveyElements"][-1]["Payload"]["Flow"][1]["EmbeddedData"]
    rows.insert(0, dict(Field="ticket", Type="Custom", Value="${rand://int/1:90}"))
    rows.append(dict(Field="site", Type="Recipient", VariableType="Nominal"))
    return data


def test_mixed_score_draw_and_contact(tmp_path):
    data = mixed()
    report = import_qsf(data)
    assert not [d for d in report.diagnostics if d.feature in ("BranchLogic", "EmbeddedData")]
    score, draw, site = report.assignments
    assert score["kind"] == "score_field_write"
    assert draw["kind"] == "random_integer"
    assert site["kind"] == "recipient_scenario_input"
    survey = Survey.from_dict(report.survey.to_dict())
    ctx = {"rating": {"answer": {"A": "High"}}, draw["draw"]: {"answer": 0.5}}
    assert survey[score["fields"]["score"]].answer_question_directly(ctx)["answer"] == 3
    assert survey[draw["question"]].answer_question_directly(ctx)["answer"] == 46
    path = tmp_path / "mixed.qsf"
    path.write_text(json.dumps(data))
    result = CliRunner().invoke(app, [
        "surveys", "import-qsf", str(path), "--output", str(tmp_path / "mixed.ep")
    ])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["data"]["score_draw_steps"] == [
        {"flow_id": "FL_score", "scores": score["fields"], "draws": {"ticket": draw["question"]}}
    ]


@pytest.mark.parametrize("change", [
    {"Field": "SCORE"}, {"Value": "${gr://SC_unknown/Score}"}, {"Value": "${e://Field/ticket}"},
])
def test_no_partial_mixed_write(change):
    data = mixed()
    data["SurveyElements"][-1]["Payload"]["Flow"][1]["EmbeddedData"][2].update(change)
    assert not any(a.get("kind") == "score_field_write" for a in import_qsf(data).assignments)


def test_recheck_visibility_of_right_operand_after_edit():
    data = pair("EqualTo")
    elements = data["SurveyElements"]
    logic = source("GreaterThan", "0", numeric=True)["SurveyElements"][-1]["Payload"]["Flow"][1]["BranchLogic"]
    locator = "q://QID1/ChoiceTextEntryValue"
    logic["0"]["0"].update(QuestionID="QID1", ChoiceLocator=locator, LeftOperand=locator)
    elements[1]["Payload"]["DisplayLogic"] = logic
    report = import_qsf(data)
    assert not [d for d in report.diagnostics if d.feature in ("DisplayLogic", "BranchLogic")]
    survey = Survey.from_dict(report.survey.to_dict())
    index = survey.question_name_to_index["matched"]
    for value in (0, 1):
        answers = {"left.answer": value, "right.answer": value}
        assert bool(survey.rule_collection.skip_question_before_running(index, answers)) == (value == 0)
