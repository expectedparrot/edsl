"""Balanced alternatives can copy previous single-choice answers as labels or codes."""

import json

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument, randomizer
from tests.surveys.test_qsf_piped_writes import write
from tests.surveys.test_qsf_stratified_allocation import branch


def source(*, recode=True, conditional=False):
    data = instrument([["first", "second"], ["matched"], ["finish"]])
    elements = data["SurveyElements"]
    for e in elements[:2]:
        e["Payload"].update(
            QuestionType="MC", Selector="SAVR",
            Choices={"9": {"Display": "Other"}, "5": {"Display": "No opinion"}},
            ChoiceOrder=[5, 9], RecodeValues={"5": 4, "9": "007"},
        )
    flow = elements[-1]["Payload"]["Flow"]
    suffix = "SelectedChoicesRecode" if recode else "ChoiceGroup/SelectedChoices"
    first = write("answers", first_value="${q://QIDfirst/" + suffix + "}",
                  second_value="${q://QIDsecond/" + suffix + "}")
    arms = []
    for index, key in enumerate(("first", "second")):
        arm = branch("QIDfirst", 5, [
            write(index, topic=key),
            write(str(index) + "copy", position="${e://Field/" + key + "_value}"),
        ], "FL_arm_" + key)
        if not conditional:
            arm["BranchLogic"]["0"]["0"].update(
                Operator="Displayed", ChoiceLocator="q://QIDfirst/DisplayableQuestion/1"
            )
        arms.append(arm)
    gate = branch("QIDfirst", 5, [flow[1]], "FL_route")
    gate["BranchLogic"]["0"]["0"] = dict(
        Type="Expression", LogicType="EmbeddedField", LeftOperand="position",
        Operator="EqualTo", RightOperand="4" if recode else "No opinion",
    )
    flow[1:2] = [first, randomizer(arms, SubSet=1, EvenPresentation=True), gate]
    flow.append(dict(Type="WebService", FlowID="FL_service", SchemaVersion=0,
                     ResponseMap=[{"key": "result", "value": "other_field"}]))
    return data


@pytest.mark.parametrize("recode", [True, False])
@pytest.mark.parametrize("conditional", [True, False])
def test_arm_reads_the_answer_from_the_selected_source(tmp_path, recode, conditional):
    report = import_qsf(source(recode=recode, conditional=conditional), allocation_scope="pair")
    assert {d.feature for d in report.diagnostics} == {"WebService"}
    copy, draw = [p for p in report.assignments if p["kind"] != "recipient_scenario_input"]
    assert draw["field_inputs"] == copy["fields"]
    assert draw["alternatives"][1]["values"]["position"] == "${e://Field/second_value}"
    json.dumps(report.assignments)
    path = tmp_path / "draw.ep"
    report.survey.git.save(path)
    survey = Survey.git.load(path, sync_coop=False)
    for index, expected in enumerate(("4", "007") if recode else ("No opinion", "Other")):
        answers = {"first": {"answer": "No opinion"}, "second": {"answer": "Other"}}
        for name in copy["fields"].values():
            answers[name] = survey[name].answer_question_directly(answers)
            assert survey[name].answer_question_directly({})["answer"] == ""
        answers[draw["question"]] = {"answer": str(index)}
        name = draw["fields"]["position"]
        assert survey[name].answer_question_directly(answers)["answer"] == expected
        assert survey.rule_collection.skip_question_before_running(
            survey.question_names.index("matched"), {name + ".answer": expected}
        ) == bool(index)
    if conditional:
        reader = next(p["fields"]["position"] for p in report.assignments
                      if p["kind"] == "recipient_scenario_input")
        assert survey[name].answer_question_directly({reader: {"answer": "previous"}})["answer"] == "previous"


@pytest.mark.parametrize("change", ["incomplete", "unknown", "conflict", "late", "sibling", "duplicate"])
def test_draw_rejects_unknown_or_ambiguous_sources(change):
    data = source()
    elements = data["SurveyElements"]
    flow = elements[-1]["Payload"]["Flow"]
    if change == "incomplete":
        del elements[0]["Payload"]["RecodeValues"]["5"]
    elif change == "unknown":
        del flow[-1]["ResponseMap"]
    elif change == "conflict":
        flow[-1]["ResponseMap"][0]["value"] = "FIRST_VALUE"
    elif change == "late":
        flow[1], flow[2] = flow[2], flow[1]
    elif change == "sibling":
        flow[2]["Flow"][0]["Flow"][1]["EmbeddedData"][0]["Value"] = "${e://Field/topic}"
    else:
        elements[0]["Payload"]["Choices"]["9"]["Display"] = "No opinion"
    report = import_qsf(data, allocation_scope="pair")
    assert any(d.feature == "Randomizer" for d in report.diagnostics)
    assert not any(p["kind"] == "balanced_allocation" for p in report.assignments)
