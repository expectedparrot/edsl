"""Slider submissions inside ordered groups, arithmetic text and illustrated feedback."""

from copy import deepcopy

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_display_graphics import DETAIL
from tests.surveys import test_qsf_display_graphics as graphics
from tests.surveys.test_qsf_matrix_statement_order import matrix_source
from tests.surveys.test_qsf_group_conditions import group
from tests.surveys.test_qsf_native_randomization import instrument, randomizer
from tests.surveys.test_qsf_numeric_routing import source

rasters = graphics.rasters
ROW = "q://QID1/ChoiceNumericEntryValue/2"


def study():
    data = instrument([["1"], ["ask"], ["other"], ["end"]])
    elements = data["SurveyElements"]
    slider, test = source(op="LessThan", value="4")
    rating = slider["SurveyElements"][0]["Payload"]
    rating.update(QuestionID="QID1", ChoiceOrder=[2], Choices={"2": {"Display": "Estimate"}})
    rating.pop("Randomization")
    elements[0]["Payload"] = rating
    test.update(QuestionID="QID1", QuestionIDFromLocator="QID1", ChoiceLocator=ROW, LeftOperand=ROW)
    elements[1]["Payload"]["QuestionText"] = "$e{" + ROW + " - 1} through $e{ " + ROW + " + 0.1 }"
    flow = elements[-1]["Payload"]["Flow"]
    first, follow, other, end = flow
    branch = slider["SurveyElements"][-1]["Payload"]["Flow"][-1]
    branch["Flow"] = [follow]
    inner = randomizer([group("FL_if", branch), other], "FL_inner")
    flow[:] = [randomizer([group("FL_outer", first, inner), end])]
    return data


def test_slider_precedes_every_inner_order():
    data = study()
    original = deepcopy(data)
    report = import_qsf(data)
    assert data == original
    assert not [d for d in report.diagnostics if d.feature != "Validation"]
    survey = Survey.from_dict(report.survey.to_dict())
    assert len([a for a in report.assignments if a["kind"] == "block_order"]) == 2
    orders = set()
    for seed in range(32):
        order = survey.draw_question_plan(order_seed=seed)["order"]
        assert order.index("trips") < min(order.index("ask"), order.index("other"))
        orders.add(tuple(order))
    assert len(orders) == 4
    for value, label in [(0, "-1 through 0.1"), (1.2, "0.2 through 1.3"), (None, " through ")]:
        text = survey["ask"].render({"trips": {"answer": value}}).question_text
        assert text.strip() == label.strip()
    rule, = survey.rule_collection.applicable_rules(survey.question_name_to_index["ask"], before_rule=True)
    for value in (0, 3.9, 4, 5):
        assert bool(rule.evaluate({"trips.answer": value})) == (value >= 4)


@pytest.mark.parametrize("case", ["later", "sibling", "wrong_row", "repeat", "subset"])
def test_no_assumption_that_source_precedes_nested_draw(case):
    data = study()
    outer = data["SurveyElements"][-1]["Payload"]["Flow"][0]
    steps = outer["Flow"][0]["Flow"]
    first, inner = steps
    if case == "later":
        steps.reverse()
    elif case == "sibling":
        outer["Flow"].append(steps.pop(0))
        outer["SubSet"] = 3
    elif case == "repeat":
        steps.append(dict(first, FlowID="FL_repeat"))
    elif case == "subset":
        steps[0] = randomizer([first, outer["Flow"][1]], "FL_sample", SubSet=1)
        outer["Flow"][1] = dict(outer["Flow"][1], FlowID="FL_copy")
    else:
        test = inner["Flow"][0]["Flow"][0]["BranchLogic"]["0"]["0"]
        test["LeftOperand"] = test["ChoiceLocator"] = ROW[:-1] + "7"
    report = import_qsf(data)
    assert any(d.feature == "Randomizer" for d in report.diagnostics)
    assert not any(a.get("flow_id") == outer["FlowID"] for a in report.assignments)


@pytest.mark.parametrize("formula", [ROW+" + 1 + 1", ROW+" - nan", ROW+" / 2", ROW[:-1]+"7 - 1"])
def test_unproven_arithmetic_stays_literal(formula):
    data = study()
    data["SurveyElements"][1]["Payload"]["QuestionText"] = "$e{" + formula + "}"
    assert any(d.feature == "PipedText" for d in import_qsf(data).diagnostics)


def feedback():
    data = study()
    elements = data["SurveyElements"]
    first, inner = elements[-1]["Payload"]["Flow"][0]["Flow"][0]["Flow"]
    elements[-1]["Payload"]["Flow"] = [first, inner["Flow"][0]["Flow"][0]["Flow"][0]]
    elements[1]["Payload"].update(
        QuestionType="DB", Selector="TB",
        QuestionText="Rate <b>${" + ROW + "}%</b>."
        + '<div style="text-align:center">' + DETAIL
        + '<div style="margin-left:10px"><span style="font-size:11px">Continue</span></div></div>',
    )
    return data


def test_feedback_binds_only_literal_picture_and_submitted_number(rasters):
    report = import_qsf(feedback(), graphics=rasters)
    assert not [d for d in report.diagnostics if d.feature in ("Media", "PipedText")]
    survey = Survey.from_dict(report.survey.to_dict())
    text = survey["ask"].question_text
    assert "trips.answer" in text and text.index("trips.answer") < text.index("scenario.") < text.index("Continue")
    css = report.humanize_schema["survey"]["custom_css"]
    assert "width: 30px" in css and "font-size: 11px" in css
    assert all('data-question-name="ask"' in line for line in css.splitlines() if "edsl-question-image" in line)
    file, = dict(report.scenario_list[0]).values()
    assert file.base64_string == rasters["IM_detail", ""].base64_string


@pytest.mark.parametrize("case", ["attribute", "file", "same_page", "extra", "template"])
def test_feedback_rejects_unbound_prompts_without_leaking_files(case, rasters):
    data = feedback()
    raw = data["SurveyElements"][1]["Payload"]
    if case == "attribute":
        raw["QuestionText"] = DETAIL.replace('alt="Detail"', 'alt="${' + ROW + '}"')
    elif case == "file":
        rasters = {}
    elif case == "extra":
        raw["QuestionText"] += DETAIL
    elif case == "template":
        raw["QuestionText"] += "{{ external }}"
    else:
        blocks = data["SurveyElements"][-2]["Payload"]
        blocks[0]["BlockElements"].extend(blocks[1]["BlockElements"])
        data["SurveyElements"][-1]["Payload"]["Flow"].pop()
    report = import_qsf(data, graphics=rasters)
    assert report.scenario_list is None
    assert any(d.feature in ("PipedText", "Media", "Template", "DB") for d in report.diagnostics)


@pytest.mark.parametrize("linked", [False, True])
def test_lone_reversal_does_not_erase_outer_order_or_hide_missing_layout(linked):
    data = instrument([["first"], ["second"]])
    elements = data["SurveyElements"]
    flow = elements[-1]["Payload"]["Flow"]
    flow[:] = [randomizer(list(flow))]
    for i in range(2 if linked else 1):
        _, raw = matrix_source()
        raw["Randomization"] = {"Type": "Advanced", "Advanced": None, "ConsistentScaleReversal": True}
        raw["QuestionID"] = elements[i]["PrimaryAttribute"]
        elements[i]["Payload"] = raw
    report = import_qsf(data)
    assert any(d.feature == "Randomization" for d in report.diagnostics)
    plans = [a for a in report.assignments if a["kind"] == "block_order"]
    if linked:
        assert not plans and any(d.feature == "Randomizer" for d in report.diagnostics)
    else:
        plan, = plans
        assert plan["question_reviews"] == [{"qid": "QIDfirst", "feature": "Randomization"}]
        assert report.choice_layouts["QIDfirst"]["randomization"] is None
