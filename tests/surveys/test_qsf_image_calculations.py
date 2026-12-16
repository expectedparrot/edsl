"""Distance formulas use successive points in the original image coordinates."""

from copy import deepcopy

import pytest

from edsl import QuestionImageClick, Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_heat_map import instrument
from tests.surveys.test_qsf_piped_writes import write


def ref(index, axis):
    return "${q://QID4/ChoiceNumericEntryValue/" + str(index) + "/" + axis + "}"


X1, X2, Y1, Y2 = ref(1, "X"), ref(2, "X"), ref(1, "Y"), ref(2, "Y")
DISTANCE = f"sqrt(({X2}-{X1})^(2)+({Y2}-{Y1})^(2))"


def source(body=DISTANCE):
    data, raw = instrument()
    raw["Clicks"] = 2
    raw["Choices"]["2"] = {"Display": "X,Y"}
    raw["Validation"]["Settings"]["ForceResponse"] = "ON"
    elements = data["SurveyElements"]
    elements[2]["Payload"][0]["BlockElements"] = [{"Type": "Question", "QuestionID": "QID4"}]
    del elements[-2]  # Drop the timer fixture.
    elements[2]["Payload"].append({
        "ID": "BL_next", "BlockElements": [{"Type": "Question", "QuestionID": "QID2"}]
    })
    flow = elements[3]["Payload"]["Flow"]
    flow.append(write("measure", distance="$e{" + body + "}"))
    term = dict(Type="Expression", LogicType="EmbeddedField", LeftOperand="distance",
                Operator="GreaterThan", RightOperand="4")
    flow.append(dict(
        Type="Branch", FlowID="FL_test",
        BranchLogic={"Type": "BooleanExpression", "0": {"Type": "If", "0": term}},
        Flow=[dict(Type="Block", ID="BL_next", FlowID="FL_follow")],
    ))
    return data, raw, flow


def convert(data):
    return import_qsf(data, graphics={"IM_map": QuestionImageClick.example().stimulus_file()})


def test_routing_on_distance_preserves_order_and_both_axes(tmp_path):
    data, _, flow = source()
    empty = "Enter Embedded Data Field Name Here..."
    flow[1]["EmbeddedData"].append(dict(Type="Recipient", Description=empty, Field=empty, VariableType="Nominal"))
    original = deepcopy(data)
    report = convert(data)
    assert data == original
    plan, = report.assignments
    assert plan["kind"] == "image_calculation"
    assert plan["operands"]["distance"] == {s[2:-1]: "Location" for s in (X1, X2, Y1, Y2)}
    path = str(tmp_path / "measure.ep")
    report.survey.save(path, sync_coop=False)
    saved = Survey.git.load(path, sync_coop=False)
    name = plan["fields"]["distance"]
    skip, = saved.rule_collection.applicable_rules(saved.question_names.index("feedback"), before_rule=True)
    for x, y, expected in [(3, 4, 5), (4, 0, 4), (0, 0, 0), (0.5, 0, 0.5)]:
        points = [dict(x=1, y=2), dict(x=1+x, y=2+y)]
        value = saved[name].answer_question_directly({"Location": {"answer": points}})["answer"]
        assert value == expected
        assert bool(skip.evaluate({name + ".answer": value})) is (expected <= 4)
    assert saved[name].answer_question_directly({})["answer"] == ""


@pytest.mark.parametrize("body", [f"{X2}/({Y2}-{Y1})", f"sqrt({X1}-{X2})"])
def test_undefined_calculation_is_blank(body):
    data, _, _ = source(body)
    report = convert(data)
    name = report.assignments[0]["fields"]["distance"]
    for points in [[], [dict(x=1, y=0)], [dict(x=1, y=0), dict(x=2, y=0)]]:
        assert report.survey[name].answer_question_directly({"Location": {"answer": points}})["answer"] == ""


@pytest.mark.parametrize("fault", [
    ref(3, "X"), ref(1, "Z"), X1 + "^(3)", X1 + "**2", "sqrt(" + X1, "sqrt(" + X1 + ")|int",
    X1 + "+${q://QID2/ChoiceTextEntryValue}", "future", "optional", "another field", "unknown setting",
])
def test_unproven_coordinate_or_expression_keeps_the_branch_under_review(fault):
    data, raw, flow = source(fault if "q://" in fault else DISTANCE)
    if fault == "future":
        flow[0], flow[1] = flow[1], flow[0]
    elif fault == "optional":
        raw["Validation"]["Settings"]["ForceResponse"] = "OFF"
    elif fault == "another field":
        flow[1]["EmbeddedData"].append(dict(Type="Recipient", Field="participant"))
    elif fault == "unknown setting":
        flow[1]["EmbeddedData"][0]["Action"] = "other"
    report = convert(data)
    assert not any(a["kind"] == "image_calculation" for a in report.assignments)
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)


def test_skipped_remeasurement_cannot_replace_a_prior_distance_or_confirmation():
    from tests.surveys.test_qsf_stratified_allocation import branch

    data, _, flow = source()
    elements = data["SurveyElements"]
    confirm = deepcopy(elements[1])
    confirm["PrimaryAttribute"] = "QID6"
    confirm["Payload"].update(QuestionID="QID6", DataExportTag="accept")
    elements.append(confirm)
    for block_id, qid in (("BL_intro", "QID1"), ("BL_confirm", "QID6")):
        elements[2]["Payload"].append(dict(
            ID=block_id, BlockElements=[dict(Type="Question", QuestionID=qid)]
        ))
    image, calculation, test = flow
    visits = [
        branch("QID1", code, [
            dict(image, FlowID=f"FL_map{i}"), dict(calculation, FlowID=f"FL_calc{i}"),
            dict(Type="Block", ID="BL_confirm", FlowID=f"FL_choice{i}"),
        ], f"FL_branch{i}")
        for i, code in enumerate(("7", "3"))
    ]
    selected = branch("QID6", "7", [], "unused")["BranchLogic"]["0"]["0"]
    test["BranchLogic"]["0"]["1"] = dict(selected, Conjunction="And")
    flow[:] = [dict(Type="Block", ID="BL_intro", FlowID="FL_first"), *visits, test]
    report = convert(data)
    assert not any(d.feature in ("BranchLogic", "EmbeddedData") for d in report.diagnostics)
    first, second = [a for a in report.assignments if a["kind"] == "image_calculation"]
    assert set(first["operands"]["distance"].values()) == {"Location"}
    assert set(second["operands"]["distance"].values()) == {"Location_2"}
    saved = Survey.from_dict(report.survey.to_dict())
    skip, = saved.rule_collection.applicable_rules(saved.question_names.index("feedback"), before_rule=True)
    for active, stale in [("Oui", "Non"), ("Non", "Oui")]:
        for wrong_distance, wrong_choice in [(True, False), (False, True)]:
            answers = {
                "consent.answer": active,
                "accept.answer": "Oui", "accept_2.answer": "Non" if wrong_choice else "Oui",
                first["fields"]["distance"] + ".answer": 5,
                second["fields"]["distance"] + ".answer": 1 if wrong_distance else 5,
            }
            assert bool(skip.evaluate(answers)) is (active == "Non")
            answers["consent.answer"] = stale
            assert bool(skip.evaluate(answers)) is (stale == "Non")


def test_referenced_legacy_placeholder_is_not_removed():
    data, _, flow = source()
    key = "Enter Embedded Data Field Name Here..."
    flow[1]["EmbeddedData"].append(dict(Type="Recipient", Field=key, Description=key, VariableType="Nominal"))
    data["SurveyElements"][0]["Payload"]["QuestionText"] = "${e://Field/" + key.replace(" ", "%20") + "}"
    assert not any(a["kind"] == "image_calculation" for a in convert(data).assignments)
