"""Option placement, the required choice and analysis recodes are independent."""

from copy import deepcopy
import json

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from edsl.interop.qsf.comprehension import required_radio
from tests.surveys.test_qsf_native_randomization import instrument, randomizer
from tests.test_cli_qsf import invoke


def check(name, kind, topic="fruit"):
    key = f"QID{name}"
    locator = f"q://{key}/SelectableChoice/7"
    rule = dict(QuestionID=key, LeftOperand=locator, ChoiceLocator=locator, Operator="Selected",
                LogicType="Question", Type="Expression")
    logic = {"Type": "BooleanExpression", "0": {"Type": "If", "0": rule}}
    choices = ["Pear", "Apple", "Plum"] if topic == "fruit" else ["Red", "Green", "Gold"]
    return dict(QuestionID=key, DataExportTag=name, QuestionType="MC", Selector="SAVR", SubSelector="TX",
                QuestionText=f"Select a {topic}", Choices={k: {"Display": v} for k, v in zip(["4", "7", "9"], choices)},
                ChoiceOrder=[4, 7, 9], Validation={"Settings": dict(Type="CustomValidation", ForceResponse="ON",
                CustomValidation={"Logic": logic})}, Randomization=dict(Type=kind, Advanced=None, TotalRandSubset=""))


def paired(joint):
    groups = [["a", "apple", "red"], ["b", "pear", "gold"]]
    if joint:
        groups.extend([["c", "plum"], ["d", "green"]])
    data = instrument(groups)
    elements = data["SurveyElements"]
    for e in elements[:-2]:
        name = e["Payload"]["DataExportTag"]
        if len(name) == 1:
            e["Payload"].update(QuestionType="DB", Selector="TB")
        else:
            e["Payload"] = check(name, "Advanced" if name in ("apple", "pear") else "All",
                                 "color" if name in ("gold", "red", "green") else "fruit")
    flow = elements[-1]["Payload"]["Flow"]
    if joint:
        arms = flow[2:] + [randomizer(flow[:2], "FL_nested", SubSet=1, EvenPresentation=True)]
    else:
        arms = [dict(Type="Branch", FlowID=f"FL_branch{i}", Flow=[b]) for i, b in enumerate(flow)]
        for block in elements[-2]["Payload"]:
            block["BlockElements"].insert(2, {"Type": "Page Break"})
            block["BlockElements"].insert(1, {"Type": "Page Break"})
    elements[-1]["Payload"]["Flow"] = [randomizer(arms, SubSet=1, EvenPresentation=True)]
    return data


@pytest.mark.parametrize("selector", ["SAHR", "SAVR"])
def test_radio_identity_survives_shuffle_and_recode(tmp_path, selector):
    data = instrument([["test"]])
    q = check("test", "All")
    q.update(Selector=selector, RecodeValues={"4": "7", "7": "55", "9": "0"})
    data["SurveyElements"][0]["Payload"] = q
    report = import_qsf(data)
    assert report.humanize_schema["questions"]["test"]["custom_validation"] == {"select_exact_answer": "Apple"}
    assert report.encode_scored_choices({"test": "Apple"})["test"]["recode"] == "55"
    assert "test" in report.survey.questions_to_randomize
    path = tmp_path / "radio.qsf"
    path.write_text(json.dumps(data))
    target = tmp_path / "radio.ep"
    status, receipt = invoke(path, target)
    assert status.exit_code == 0, status.output
    assert receipt["data"]["required_radio_answers"] == [
        dict(qid="QIDtest", question_name="test", choice_id="7", answer="Apple")
    ]
    assert Survey.git.load(target, sync_coop=False)["test"].question_options == ["Pear", "Apple", "Plum"]


@pytest.mark.parametrize("case", [
    "op", "wrong_question", "other_operand", "second", "optional", "unavailable", "duplicate",
    "carry", "inactive", "locator", "translated", "blank", "write_in", "display", "default", "template",
])
def test_do_not_invent_checks(case):
    q = check("test", "All")
    settings = q["Validation"]["Settings"]
    logic = settings["CustomValidation"]["Logic"]
    rule = logic["0"]["0"]
    if case == "op":
        rule["Operator"] = "NotSelected"
    elif case == "wrong_question":
        rule["QuestionIDFromLocator"] = "QIDother"
    elif case == "other_operand":
        rule["LeftOperand"] = "q://QIDtest/SelectableChoice/9"
    elif case == "second":
        logic["0"]["1"] = deepcopy(rule)
    elif case == "optional":
        settings["ForceResponse"] = "OFF"
    elif case == "unavailable":
        rule["LeftOperand"] = rule["ChoiceLocator"] = "q://QIDtest/SelectableChoice/8"
    elif case == "duplicate":
        q["Choices"]["9"]["Display"] = "<b>Apple</b>"
    elif case == "carry":
        q["DynamicChoices"] = {"QuestionID": "QIDearlier"}
    elif case == "inactive":
        settings["Type"] = "None"
    elif case == "locator":
        rule["LeftOperand"] = rule["ChoiceLocator"] = "q://QIDother/SelectableChoice/7"
    elif case == "translated":
        q["Language"] = {"ES": {}}
    elif case == "blank":
        q["Choices"]["4"]["Display"] = " "
    elif case == "write_in":
        q["Choices"]["9"]["TextEntry"] = True
    elif case == "display":
        q["ChoiceDisplayLogic"] = {"9": {}}
    elif case == "default":
        q["DefaultChoices"] = {"7": True}
    else:
        q["Choices"]["7"]["Display"] = "${e://Field/name}"
    assert required_radio(q) is None


@pytest.mark.parametrize("joint", [True, False])
def test_parallel_checks(joint):
    data = paired(joint)
    original = deepcopy(data)
    report = import_qsf(data, allocation_scope="checks")
    assert set(report.inferred_option_orders) == {"QIDapple", "QIDpear"}
    for key, info in report.inferred_option_orders.items():
        assert info["randomization"] == {"Type": "None" if joint else "All"}
        assert info["witnesses"] == ["QIDred", "QIDgold"]
        assert report.choice_layouts[key]["randomization"] is None
        assert any(d.feature == "InferredOptionOrder" and d.source_id == key for d in report.diagnostics)
    assert data == original
    decisions = {k: dict(v, randomization={"Type": "All" if joint else "None"})
                 for k, v in report.choice_layouts.items()}
    confirmed = import_qsf(data, allocation_scope="checks", choice_layouts=decisions)
    assert not confirmed.inferred_option_orders
    for target in (report, confirmed):
        for row in target.questions:
            if row["qid"] in decisions:
                assert row["required_radio"] == {"choice_id": "7", "answer": "Apple"}


@pytest.mark.parametrize("joint", [True, False])
@pytest.mark.parametrize("change", ["answer", "next", "balanced", "sampling", "missing", "position", "different", "flow"])
def test_partial_and_inconsistent_pairs_are_left_for_review(joint, change):
    data = paired(joint)
    elements = data["SurveyElements"]
    first, neighbor = [e["Payload"] for e in elements[1:3]]
    if change == "answer":
        rule = first["Validation"]["Settings"]["CustomValidation"]["Logic"]["0"]["0"]
        rule["LeftOperand"] = rule["ChoiceLocator"] = "q://QIDapple/SelectableChoice/4"
    elif change == "next":
        neighbor["Randomization"]["Type"] = "None"
    elif change == "balanced":
        first["Randomization"]["EvenPresentation"] = True
    elif change == "sampling":
        first["Randomization"]["TotalRandSubset"] = "1"
    elif change == "missing":
        neighbor["Randomization"]["Type"] = "Advanced"
    elif change == "position":
        first["ChoiceOrder"].reverse()
    elif change == "different":
        first["QuestionText"] = "Something else"
    elif change == "flow":
        elements[-1]["Payload"]["Flow"][0]["EvenPresentation"] = False
    assert not import_qsf(data, allocation_scope="checks").inferred_option_orders
