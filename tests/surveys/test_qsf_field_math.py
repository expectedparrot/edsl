from copy import deepcopy

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_slider_fields import slider_source


def ratio_source():
    data, write = slider_source()
    write["EmbeddedData"].pop(0)
    write["EmbeddedData"][0]["Value"] = "$e{ (q://QID1/TotalSum - 5) / ${q://QID2/TotalSum} }"
    return data, write, data["SurveyElements"][-1]["Payload"]["Flow"]


def test_quotient_routing_survives_save(tmp_path):
    data, _, _ = ratio_source()
    report = import_qsf(data)
    path = str(tmp_path / "quotient.ep")
    report.survey.save(path, sync_coop=False)
    survey = Survey.git.load(path, sync_coop=False)
    (assignment,) = report.assignments
    assert assignment["kind"] == "arithmetic_write"
    name = assignment["fields"]["difference"]
    (skip,) = survey.rule_collection.applicable_rules(survey.question_names.index("follow"), before_rule=True)
    for a, b, expected, skipped in (
        (10, 2, 2.5, False), (5, 1, 0, False), (1, 2, -2, True),
        (2, 0, "", True), (None, 2, "", True), ("", 2, "", True),
    ):
        answer = survey[name].answer_question_directly({"a": {"answer": a}, "b": {"answer": b}})
        assert answer["answer"] == expected
        assert bool(skip.evaluate({name + ".answer": expected})) is skipped
    assert survey[name].answer_question_directly({})["answer"] == ""


def test_rounded_field_versions_and_overrides():
    data, write, flow = ratio_source()
    write["EmbeddedData"][0]["Field"] = "ratio"
    rounding = deepcopy(write)
    rounding["FlowID"] = "FL_round"
    rounding["EmbeddedData"][0].update(
        Field="difference", Value="$e{round(e://Field/ratio * 2 + 1, 0)}"
    )
    branch = deepcopy(flow[-1])
    branch["FlowID"] = "FL_bound"
    replacement = deepcopy(rounding)
    replacement["FlowID"] = "FL_limit"
    replacement["EmbeddedData"][0]["Value"] = "10"
    branch["Flow"] = [replacement]
    branch["BranchLogic"]["0"]["0"].update(Operator="GreaterThan", RightOperand="10")
    flow[2:2] = [rounding, branch]
    report = import_qsf(data)
    assert not any(d.feature == "BranchLogic" for d in report.diagnostics)
    first, second, last = report.assignments
    name = first["fields"]["ratio"]
    rounded = second["fields"]["difference"]
    limit = last["fields"]["difference"]
    assert name == second["operands"]["difference"]["e://Field/ratio"]
    marker = last["condition_question"]
    for x, expected in [(0.75, 3), (-1.75, -3), (6, 13), ("", "")]:
        value = report.survey[rounded].answer_question_directly({name: {"answer": x}})
        assert value["answer"] == expected
        ctx = {rounded: value}
        if expected == 13:
            ctx[marker] = {"answer": "taken"}
        result = report.survey[limit].answer_question_directly(ctx)
        assert result["answer"] == ("10" if expected == 13 else str(expected))


@pytest.mark.parametrize("body", [
    "q://QID1/TotalSum ** 2", "q://QID1/TotalSum + e://Field/difference",
    "q://QID1/TotalSum + e://Field/future", "q://QID1/TotalSum | int",
    "q://QID1/TotalSum + 1e50", "q://QID1/TotalSum + (1 + 2",
    "round(q://QID1/TotalSum, 1)", "q://QID1/TotalSum + {{bad}}",
    "q://QID1/ChoiceTextEntryValue + 1", "q://QID1/TotalSum +" + "2+" * 140 + "1",
])
def test_unknown_or_ambiguous_calculation_blocks_whole_write(body):
    data, write, _ = ratio_source()
    write["EmbeddedData"].append(dict(write["EmbeddedData"][0], Field="other", Value="$e{" + body + "}"))
    report = import_qsf(data)
    assert not report.assignments
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)


def test_numeric_entry_nested_division_and_missing_source():
    data, write, _ = ratio_source()
    for q in data["SurveyElements"][:2]:
        raw = q["Payload"]
        raw.update(QuestionType="TE", Selector="SL", Validation={"Settings": {
            "ForceResponse": "OFF", "Type": "ContentType", "ContentType": "ValidNumber",
            "ValidNumber": {"Min": "", "Max": "", "NumDecimals": "0"},
        }})
        for key in ("Choices", "ChoiceOrder", "Configuration"):
            raw.pop(key)
    write["EmbeddedData"][0]["Value"] = (
        "$e{ q://QID1/ChoiceTextEntryValue / (100 / q://QID2/ChoiceTextEntryValue) }"
    )
    report = import_qsf(data)
    compute = report.survey[report.assignments[0]["fields"]["difference"]]
    for a, b, result in [(2, 25, 0.5), (2, 0, ""), (None, 4, ""), (0, 3, 0)]:
        assert compute.answer_question_directly({"a": {"answer": a}, "b": {"answer": b}})["answer"] == result


def test_summary_pipes_values_only_when_all_pictures_can_be_bound(tmp_path):
    from tests.surveys.test_qsf_side_by_side import picture_table

    _, _, images = picture_table(tmp_path)
    data, _, _ = ratio_source()
    prompt = data["SurveyElements"][2]["Payload"]
    prompt.update(QuestionType="MC", Selector="SAVR", ChoiceOrder=["1", "2"],
                  Choices={"1": {"Display": "Agree"}, "2": {"Display": "Disagree"}})
    picture = '<img src="https://example.qualtrics.com/CP/Graphic.php?IM=IM_{}">'
    prompt["QuestionText"] = (
        picture.format("left") + " First ${q://QID1/TotalSum} "
        + picture.format("right") + " Second ${q://QID2/TotalSum}"
    )
    text = import_qsf(data, graphics=images).survey["follow"].question_text
    assert text.index("IM_left") < text.index("a.answer") < text.index("IM_right") < text.index("b.answer")
    assert "${q://" in import_qsf(data, graphics={("IM_left", ""): images["IM_left", ""]}).survey["follow"].question_text


def recode_source():
    data, write, flow = ratio_source()
    for e in data["SurveyElements"][:2]:
        e["Payload"].update(
            QuestionType="MC", Selector="SAVR", SubSelector="TX", Configuration={},
            Choices={"3": {"Display": "Low"}, "7": {"Display": "High"}},
            ChoiceOrder=[7, 3], RecodeValues={"3": "-02", "7": 1},
            Validation={"Settings": {"ForceResponse": "ON", "Type": "None"}},
        )
    write["EmbeddedData"][0]["Value"] = (
        "$e{ 1 - (1 - q://QID1/SelectedChoicesRecode) * (1 - ${q://QID2/SelectedChoicesRecode}) }"
    )
    flow[-1]["BranchLogic"]["0"]["0"].update(Operator="EqualTo", RightOperand="1")
    return data, write


def test_integer_products_use_explicit_codes_and_recompute_on_edits():
    data, _ = recode_source()
    report = import_qsf(data)
    plan, = report.assignments
    name = plan["fields"]["difference"]
    assert set(plan["operands"]["difference"].values()) == {"a", "b"}
    survey = Survey.from_dict(report.survey.to_dict())
    skip, = survey.rule_collection.applicable_rules(survey.question_names.index("follow"), before_rule=True)
    for x, y, expected in (("Low", "Low", -8), ("High", "Low", 1), ("Low", "High", 1),
                           ("Low", "missing", ""), (None, "Low", "")):
        answer = survey[name].answer_question_directly({"a": {"answer": x}, "b": {"answer": y}})
        assert answer["answer"] == expected
        assert bool(skip.evaluate({name + ".answer": expected})) == (expected != 1)
    assert survey[name].answer_question_directly({})["answer"] == ""


@pytest.mark.parametrize("change", [
    {"RecodeValues": {"7": 1}}, {"RecodeValues": {"7": 1, "3": "3.2"}},
    {"Validation": {"Settings": {"ForceResponse": "OFF"}}},
])
def test_unresolved_recode_does_not_mask_independent_sibling(change):
    data, write = recode_source()
    data["SurveyElements"][0]["Payload"].update(change)
    write["EmbeddedData"].append(dict(write["EmbeddedData"][0], Field="other",
                                      Value="$e{ q://QID2/SelectedChoicesRecode + 1 }"))
    report = import_qsf(data)
    plan, = report.assignments
    assert set(plan["fields"]) == {"other"} and plan["unresolved_fields"] == ["difference"]
    assert any(d.feature == "BranchLogic" for d in report.diagnostics)
    assert any(d.feature == "EmbeddedData" and "difference" in d.message for d in report.diagnostics)


def test_default_codes_require_agreement_of_choice_ids_and_order():
    data, _ = recode_source()
    source = data["SurveyElements"][0]["Payload"]
    source.pop("RecodeValues")
    source.update(Choices={"2": {"Display": "B"}, "1": {"Display": "A"}}, ChoiceOrder=[1, 2])
    report = import_qsf(data)
    plan, = report.assignments
    assert "RecodeValues" not in source
    assert plan["default_recodes"] == {"QID1": {"1": 1, "2": 2}}
    assert any(d.feature == "RecodeValues" for d in report.diagnostics)
    item = Survey.from_dict(report.survey.to_dict())[plan["fields"]["difference"]]
    assert item.answer_question_directly({"a": {"answer": "B"}, "b": {"answer": "Low"}})["answer"] == 4
    for change in ({"ChoiceOrder": [2, 1]}, {"RecodeValues": {}},
                   {"RecodeValues": None}, {"Randomization": {"Type": "All"}}):
        original = dict(source)
        source.update(change)
        assert not any(p.get("default_recodes") for p in import_qsf(data).assignments)
        source.clear()
        source.update(original)


def deleted_source():
    data, write = recode_source()
    elements = data["SurveyElements"]
    blocks = elements[-2]["Payload"]
    blocks[0]["Type"] = "Trash"
    for e in elements[:2]:
        e["Payload"]["RecodeValues"] = {"3": "0", "7": 1}
    flow = elements[-1]["Payload"]["Flow"]
    flow[:] = [flow[-1]["Flow"][0], write]
    return data, write, blocks, flow


def test_isolated_deleted_scores_retain_provenance_and_guard_live_factors():
    data, write, blocks, flow = deleted_source()
    report = import_qsf(data)
    plan, = report.assignments
    assert plan["deleted_recode_inputs"] == {"difference": ["QID1", "QID2"]}
    assert set(plan["operands"]["difference"].values()) == {None}
    assert any(d.feature == "DeletedRecode" for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    assert survey[plan["fields"]["difference"]].answer_question_directly({})["answer"] == 0

    blocks[1]["BlockElements"].append(blocks[0]["BlockElements"].pop())
    assert not import_qsf(data).assignments  # Live term survives.
    write["EmbeddedData"][0]["Value"] = "$e{ 4 - q://QID1/SelectedChoicesRecode * q://QID2/SelectedChoicesRecode }"
    report = import_qsf(data)
    plan, = report.assignments
    assert plan["deleted_recode_inputs"] == {"difference": ["QID1"]}
    question = report.survey[plan["fields"]["difference"]]
    assert question.answer_question_directly({})["answer"] == ""
    for answer in ("Low", "High"):
        assert question.answer_question_directly({"b": {"answer": answer}})["answer"] == 4


@pytest.mark.parametrize("change", ["absent", "unused", "retained", "default", "code", "direct", "indirect", "prompt"])
def test_deleted_score_inference_fails_closed(change):
    data, write, blocks, flow = deleted_source()
    elements = data["SurveyElements"]
    if change == "absent":
        elements.pop(0)
    elif change == "unused":
        blocks[0]["Type"] = "Standard"
    elif change == "retained":
        blocks.append(dict(blocks[0], Type="Standard", ID="BL_unused"))
    elif change == "default":
        elements[0]["Payload"]["DefaultChoices"] = {"3": True}
    elif change == "code":
        elements[0]["Payload"]["RecodeValues"]["7"] = 2
    elif change == "prompt":
        elements[2]["Payload"]["QuestionText"] = "Value: ${e://Field/DIFFERENCE}"
    else:
        _, _, original = ratio_source()
        branch = original[-1]
        if change == "indirect":
            second = deepcopy(write)
            second["FlowID"] = "FL_second"
            second["EmbeddedData"][0].update(Field="computed", Value="$e{ e://Field/difference + 1 }")
            flow.append(second)
            branch["BranchLogic"]["0"]["0"]["LeftOperand"] = "computed"
        flow.append(branch)
    report = import_qsf(data)
    assert not any(p.get("deleted_recode_inputs") for p in report.assignments)
    assert any(d.feature == "EmbeddedData" for d in report.diagnostics)
