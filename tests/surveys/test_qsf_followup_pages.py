"""A submit boundary separates fixed display rules from live form conditions."""

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from edsl.surveys.in_page_conditions import group_navigation_survey, is_visible
from tests.surveys.test_qsf_matrix_statement_order import cell_branch_source
from tests.surveys.test_qsf_native_randomization import instrument
from tests.surveys.test_qsf_stratified_allocation import branch, exposure_route


def choice(payload):
    payload.update(
        QuestionType="MC", Selector="SAVR", ChoiceOrder=["5", "7"],
        Choices={"5": {"Display": "Yes"}, "7": {"Display": "No"}},
    )


def condition(source, *, live=False):
    logic = branch("QID" + source, 5, [], "FL_if")["BranchLogic"]
    return dict(logic, inPage=live)


def followups():
    data = instrument([["start", "screen", "detail", "reason", "end"]])
    start, screen, detail, reason, *_ = [e["Payload"] for e in data["SurveyElements"]]
    for question in (start, screen, detail):
        choice(question)
    screen["DisplayLogic"] = condition("start")
    detail["InPageDisplayLogic"] = condition("screen", live=True)
    group = reason["InPageDisplayLogic"] = condition("screen", live=True)
    group["0"]["1"] = dict(condition("detail")["0"]["0"], Conjuction="And")
    return data


def test_followup_owns_its_reactive_children_and_keeps_the_parent_guard():
    report = import_qsf(followups())
    assert not report.diagnostics
    survey = Survey.from_dict(report.survey.to_dict())
    live = report.in_page_conditions
    assert set(live) == {"detail", "reason"}
    grouped = group_navigation_survey(survey, live)
    first = grouped.next_group()
    assert first["question_names"] == ["start"]
    assert grouped.next_group(first["group_name"], {"start": "Yes"})["question_names"] == [
        "screen", "detail", "reason",
    ]
    for start, screen, detail, expected in [
        ("No", "Yes", "Yes", []),
        ("Yes", "No", "Yes", ["screen"]),
        ("Yes", "Yes", "No", ["screen", "detail"]),
        ("Yes", "Yes", "Yes", ["screen", "detail", "reason"]),
    ]:
        answers = dict(start=start, screen=screen, detail=detail)
        assert exposure_route(survey, answers) == ["start", *expected, "end"]
        if start == "Yes":
            assert is_visible(live["reason"], answers) == ("reason" in expected)
        else:
            assert exposure_route(grouped, answers) == ["start", "end"]


def test_live_choice_from_before_an_implicit_break_uses_its_submitted_value():
    data = instrument([["start", "detail", "break_here", "later", "end"]])
    start, detail, boundary, later, *_ = [e["Payload"] for e in data["SurveyElements"]]
    choice(start)
    choice(detail)
    detail["InPageDisplayLogic"] = condition("start", live=True)
    boundary["DisplayLogic"] = condition("start")
    later["InPageDisplayLogic"] = condition("detail", live=True)
    report = import_qsf(data)
    assert not report.diagnostics
    assert set(report.in_page_conditions) == {"detail"}
    survey = Survey.from_dict(report.survey.to_dict())
    assert exposure_route(survey, {"start": "No", "detail": "Yes"}) == ["start", "end"]
    for answer in ("No", "Yes", None):
        route = exposure_route(survey, {"start": "Yes", "detail": answer})
        assert ("later" in route) == (answer == "Yes")


@pytest.mark.parametrize("flow_branch", [True, False])
def test_guarded_matrix_requires_a_visible_submitted_row(flow_branch):
    data = instrument([["start"], ["rating"], ["yes"], ["no"], ["finish"]])
    elements = data["SurveyElements"]
    choice(elements[0]["Payload"])
    source = cell_branch_source()["SurveyElements"]
    elements[1] = source[0]
    elements[1]["Payload"]["DisplayLogic"] = condition("start")
    for i in (2, 3):
        node = source[-1]["Payload"]["Flow"][i-1]
        if flow_branch:
            flow = elements[-1]["Payload"]["Flow"]
            flow[i] = dict(node, Flow=[flow[i]])
        else:
            elements[i]["Payload"]["DisplayLogic"] = node["BranchLogic"]
    report = import_qsf(data)
    assert not report.diagnostics
    survey = Survey.from_dict(report.survey.to_dict())
    for start, value, expected in [
        ("No", "Low", []), ("No", "High", []), ("Yes", None, ["rating"]),
        ("Yes", "Low", ["rating", "yes"]), ("Yes", "High", ["rating", "no"]),
    ]:
        rating = {"Bob's {item}": value} if value else {"A": "High"}
        route = exposure_route(survey, dict(start=start, rating=rating))
        assert route == ["start", *expected, "finish"]


@pytest.mark.parametrize("operator", ["Displayed", "NotDisplayed"])
def test_prior_slider_visibility_uses_guard_even_when_no_answer(operator):
    data = instrument([["start"], ["rating"], ["later"], ["end"]])
    start, rating, later, *_ = [e["Payload"] for e in data["SurveyElements"]]
    choice(start)
    rating.update(
        QuestionType="Slider", Selector="HSLIDER", Choices={"9": {"Display": "rating"}},
        ChoiceOrder=["9"], DisplayLogic=condition("start"),
        Configuration={"CSSliderMin": 0, "CSSliderMax": 100, "NumDecimals": 1},
    )
    logic = later["InPageDisplayLogic"] = condition("rating", live=True)
    test = logic["0"]["0"]
    test.update(ChoiceLocator="q://QIDrating/ChoiceNumericEntryValue/9",
                LeftOperand="q://QIDrating/ChoiceDisplayed/9", Operator=operator)
    report = import_qsf(data)
    assert not report.diagnostics
    survey = Survey.from_dict(report.survey.to_dict())
    for answer in ("Yes", "No"):
        route = exposure_route(survey, {"start": answer})
        assert ("later" in route) == ((answer == "Yes") == (operator == "Displayed"))
    test["LeftOperand"] += "0"
    assert any(d.feature == "DisplayLogic" for d in import_qsf(data).diagnostics)
