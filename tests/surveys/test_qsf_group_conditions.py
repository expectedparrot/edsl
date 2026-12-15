"""Flow conditions inside whole-group shuffles use the realized visit order."""

from copy import deepcopy
from unittest.mock import patch

import pytest

from edsl import Agent, Model, Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument, randomizer
from tests.surveys.test_qsf_numeric_routing import source


def group(name, *steps):
    return dict(Type="Group", FlowID=name, Flow=list(steps))


def fixture(operator="Empty", *, balanced=False):
    data = instrument([["trips"], ["intro"], ["follow"], ["finish"]])
    elements = data["SurveyElements"]
    slider, _ = source(op=operator, value=None)
    elements[0] = slider["SurveyElements"][0]
    elements[0]["Payload"].update(
        Choices={"2": {"Display": "Train"}}, ChoiceOrder=["2"],
        Validation={"Settings": {"ForceResponse": "ON", "ForceResponseType": "ON", "Type": "None"}},
    )
    flow = elements[-1]["Payload"]["Flow"]
    rating, intro, follow, finish = flow
    branch = slider["SurveyElements"][-1]["Payload"]["Flow"][-1]
    branch["Flow"] = [follow]
    draw = randomizer(
        [rating, dict(rating, FlowID="FL_again")], "FL_sample", SubSet=1,
        EvenPresentation=balanced,
    )
    flow[:] = [randomizer([group("FL_task", intro, branch), group("FL_rate", draw)]), finish]
    return data, branch, draw


@pytest.mark.parametrize("operator", ["Empty", "NotEmpty"])
@pytest.mark.parametrize("balanced", [False, True])
def test_required_slider_in_sibling_uses_saved_positions(operator, balanced, tmp_path):
    data, _, _ = fixture(operator, balanced=balanced)
    original = deepcopy(data)
    report = import_qsf(data, allocation_scope="study")
    assert data == original
    assert all(d.feature == "Validation" for d in report.diagnostics)
    (gate,) = [a for a in report.assignments if a.get("kind") == "block_precedence"]
    assert gate["source_qid"] == "QIDtrips"
    path = str(tmp_path / "groups.ep")
    report.survey.git.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    observed = set()
    for seed in range(30):
        plan = survey.draw_question_plan(order_seed=seed)
        first = plan["block_order"][gate["order"]][0] == gate["source_block"]
        if first in observed:
            continue
        observed.add(first)
        with patch("edsl.runner.service.draw_question_plan", return_value=plan):
            result = survey.by(Agent(traits={"respondent_id": str(seed)})).by(Model("test", canned_response="0")).run(
                cache=False, disable_remote_cache=True, disable_remote_inference=True,
                stop_on_exceptions=True, progress_bar=False,
            )[0]
        assert result.answer[gate["question"]] == ("yes" if first else "no")
        assert (result.answer.get("follow") is not None) == (first == (operator == "NotEmpty"))
        assert result.answer["finish"] == "0"
    assert observed == {True, False}


@pytest.mark.parametrize("case", [
    "optional", "missing", "different_row", "earlier_copy", "conditional",
    "hidden", "subset", "wrong_locator", "wrong_operator", "timed", "jump", "default",
])
def test_unproven_sibling_presence_stays_in_review(case):
    data, branch, draw = fixture()
    elements = data["SurveyElements"]
    slider = elements[0]["Payload"]
    test = branch["BranchLogic"]["0"]["0"]
    flow = elements[-1]["Payload"]["Flow"]
    if case == "optional":
        del slider["Validation"]
    if case == "missing":
        draw["Flow"][1]["ID"] = "BL_1"
    if case == "different_row":
        test["ChoiceLocator"] = test["LeftOperand"] = "q://QIDtrips/ChoiceNumericEntryValue/7"
    if case == "earlier_copy":
        flow.insert(0, dict(draw["Flow"][0], FlowID="FL_previous"))
    if case == "conditional":
        slider["DisplayLogic"] = branch["BranchLogic"]
    if case == "hidden":
        test["_HiddenExpression"] = True
    if case == "subset":
        flow[0]["SubSet"] = 1
    if case == "wrong_locator":
        test["QuestionIDFromLocator"] = "QIDintro"
    if case == "wrong_operator":
        test.update(Operator="EqualTo", RightOperand="0")
    if case == "jump":
        elements[-2]["Payload"][0]["BlockElements"][0]["SkipLogic"] = [{"Condition": "Selected"}]
    if case == "default":
        slider["DefaultChoices"] = {"2": {"Value": "2"}}
    if case == "timed":
        timer = elements[1]["Payload"]
        timer.update(QuestionType="Timing", Selector="PageTimer", Configuration={"MaxSeconds": "3"})
        blocks = elements[-2]["Payload"]
        blocks[0]["BlockElements"].extend(blocks[1]["BlockElements"])
    report = import_qsf(data, allocation_scope="study")
    assert not any(a.get("kind") == "block_precedence" for a in report.assignments)
    assert any(d.feature in ("Randomizer", "BranchLogic") for d in report.diagnostics)


@pytest.mark.parametrize("operator", ["Selected", "NotSelected"])
def test_earlier_screener_moves_with_its_follow_up(operator):
    data, branch, _ = fixture()
    elements = data["SurveyElements"]
    elements[1]["Payload"].update(
        QuestionType="MC", Selector="SAVR", SubSelector="TX", ChoiceOrder=["1", "2"],
        Choices={"1": {"Display": "Yes"}, "2": {"Display": "No"}},
    )
    locator = "q://QIDintro/SelectableChoice/1"
    branch["BranchLogic"]["0"]["0"].update(
        QuestionID="QIDintro", QuestionIDFromLocator="QIDintro",
        LeftOperand=locator, ChoiceLocator=locator, Operator=operator,
    )
    report = import_qsf(data, allocation_scope="study")
    assert all(d.feature == "Validation" for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    assert any(a.get("kind") == "block_order" for a in report.assignments)
    assert not any(a.get("kind") == "block_precedence" for a in report.assignments)
    (skip,) = survey.rule_collection.applicable_rules(survey.question_names.index("follow"), before_rule=True)
    for answer in ("Yes", "No"):
        assert bool(skip.evaluate({"intro.answer": answer})) == ((answer == "Yes") != (operator == "Selected"))
