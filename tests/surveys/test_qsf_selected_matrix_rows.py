"""Submitted choices filter matrix rows before the grid is shuffled."""

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from edsl.runner.question_resolution import resolve_question_data
from tests.surveys.test_qsf_native_randomization import instrument, randomizer
from tests.surveys.test_qsf_stratified_allocation import branch


def make_grid(operator="Selected"):
    data = instrument([["used"], ["rate"]])
    first, grid, _, flow = data["SurveyElements"]
    first["Payload"].update(
        QuestionType="MC", Selector="MAVR",
        Choices={"2": {"Display": "Bus"}, "4": {"Display": "Rail"}},
        ChoiceOrder=["2", "4"],
    )
    choices = {}
    for key, choice in [("8", "2"), ("3", "4")]:
        logic = branch("QIDused", choice, [], "FL_test")["BranchLogic"]
        logic["0"]["0"]["Operator"] = operator
        choices[key] = {"Display": "Repeat", "DisplayLogic": logic}
    grid["Payload"].update(
        QuestionType="Matrix", Selector="Likert", SubSelector="SingleAnswer",
        Choices=choices, ChoiceOrder=list(choices),
        Answers={"1": {"Display": "Low"}, "2": {"Display": "High"}},
        Randomization={"Type": "All"},
        Validation={"Settings": {"ForceResponse": "OFF", "Type": "None"}},
    )
    return data, grid["Payload"], flow["Payload"]["Flow"]


@pytest.mark.parametrize("operator", ["Selected", "NotSelected"])
def test_shuffle_only_eligible_keys_after_reopening(operator):
    data, _, _ = make_grid(operator)
    report = import_qsf(data)
    assert not report.diagnostics
    saved = Survey.from_dict(report.survey.to_dict())
    grid = saved["rate"]
    assert grid.randomize_items
    for picked in ([], ["Bus"], ["Rail"], ["Bus", "Rail"]):
        expected = {
            key for key, name in [("row_8", "Bus"), ("row_3", "Rail")]
            if (name in picked) == (operator == "Selected")
        }
        rule, = saved.rule_collection.applicable_rules(1, before_rule=True)
        assert rule.evaluate({"used.answer": picked}) == (not expected)
        if not expected:
            continue
        orders = set()
        for seed in range(12):
            shown = resolve_question_data(grid.to_dict(), {"used": picked}, {}, item_randomization_seed=seed)
            assert shown["item_labels"] == dict.fromkeys(expected, "Repeat")
            assert set(shown["question_items"]) == expected
            orders.add(tuple(shown["question_items"]))
        assert len(orders) == len(expected)


def test_fixed_row_keeps_grid_when_nothing_was_picked():
    data, grid, _ = make_grid()
    del grid["Choices"]["8"]["DisplayLogic"]
    saved = import_qsf(data).survey
    assert not saved.rule_collection.applicable_rules(1, before_rule=True)
    assert saved["rate"].render({"used": {"answer": []}}).question_items == ["row_8"]


@pytest.mark.parametrize("case", ["future", "stale", "hidden", "operand", "same_page", "shuffled"])
def test_unsupported_sources_leave_review(case):
    data, grid, flow = make_grid("NotSelected")
    test = grid["Choices"]["8"]["DisplayLogic"]["0"]["0"]
    if case == "future":
        flow.reverse()
    if case == "stale":
        test["QuestionIDFromLocator"] = "QIDold"
    if case == "hidden":
        test["_HiddenExpression"] = True
    if case == "operand":
        test["RightOperand"] = "other"
    if case == "same_page":
        a, b = data["SurveyElements"][-2]["Payload"]
        a["BlockElements"].extend(b["BlockElements"])
        flow.pop()
    if case == "shuffled":
        flow[:] = [randomizer(flow[:])]
    report = import_qsf(data)
    assert any(d.feature == "DisplayLogic" for d in report.diagnostics)


@pytest.mark.parametrize("supported", [True, False])
def test_challenge_stays_in_balanced_subset_only_when_mapped(supported):
    data = instrument([["a"], ["b", "verify"], ["c"]])
    data["SurveyElements"][2]["Payload"].update(
        QuestionType="Captcha", Selector="V2" if supported else "Unknown",
    )
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    flow[:] = [randomizer(flow[:], SubSet=2, EvenPresentation=True)]
    report = import_qsf(data, allocation_scope="test")
    assert any(d.category == "human_verification" for d in report.diagnostics)
    if not supported:
        assert any(d.feature == "Randomizer" for d in report.diagnostics)
        assert "verify" not in report.survey.question_names
        return
    assert report.humanize_schema["questions"]["verify"]["human_verification"] == "turnstile"
    assert not any(d.feature == "Randomizer" for d in report.diagnostics)
    draw, = [a for a in report.assignments if a["kind"] == "balanced_block_subset"]
    assert draw["alternatives"][1]["questions"] == ["b", "verify"]


def test_skipping_a_branch_does_not_reveal_unselected_rows():
    data, _, flow = make_grid("NotSelected")
    shell = instrument([["consent"]])
    intro, blocks, root = shell["SurveyElements"]
    intro["Payload"].update(
        QuestionType="MC", Selector="SAVR", Choices={"1": {"Display": "Yes"}, "2": {"Display": "No"}},
        ChoiceOrder=["1", "2"],
    )
    blocks["Payload"][0]["ID"] = "BL_gate"
    gate = root["Payload"]["Flow"][0]
    gate.update(ID="BL_gate", FlowID="FL_gate")
    data["SurveyElements"].insert(0, intro)
    data["SurveyElements"][-2]["Payload"].extend(blocks["Payload"])
    flow[:] = [gate, branch("QIDconsent", "1", flow[:], "FL_arm")]
    report = import_qsf(data)
    assert not report.diagnostics
    survey = Survey.from_dict(report.survey.to_dict())
    assert isinstance(survey["rate"].question_items, str)
    rules = survey.rule_collection.applicable_rules(2, before_rule=True)
    for state, expected in [
        ({"consent.answer": "No"}, True),
        ({"consent.answer": "No", "used.answer": ["Rail"]}, True),
        ({"consent.answer": "Yes", "used.answer": []}, False),
        ({"consent.answer": "Yes", "used.answer": ["Rail", "Bus"]}, True),
    ]:
        assert any(r.evaluate(state) for r in rules) == expected
