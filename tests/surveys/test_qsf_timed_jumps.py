"""Question-level routing and conditional recaps survive a round trip."""

import json

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_entry_conditions import jump_source
from tests.surveys.test_qsf_native_randomization import instrument
from tests.surveys.test_qsf_page_timers import source as timed_page
from tests.test_cli_qsf import invoke


def test_form_jump_reads_the_only_named_field():
    data, rule = jump_source("LessThan", "18", False)
    data["SurveyElements"][0]["Payload"].update(
        Selector="FORM", ChoiceOrder=["9"], Choices={"9": {"Display": "Age"}}
    )
    rule["ChoiceLocator"] = rule["Locator"] = rule["Locator"] + "/9"
    report = import_qsf(data)
    assert report.skips[0]["status"] == "compiled"
    survey = Survey.from_dict(report.survey.to_dict())
    for value in ("17.99", " 017 ", "0", "18", "", "17 and True", None):
        answer = {survey.question_names[0]: value}
        expected = "finish" if value in ("17.99", " 017 ", "0") else "detail"
        assert survey.next_question(survey.question_names[0], answer).question_name == expected
    rule["ChoiceLocator"] = rule["Locator"] = rule["Locator"][:-1] + "1"
    assert import_qsf(data).skips[0]["status"] == "review"


def jump(kind):
    data = instrument([("1", "2", "3", "4", "5")])
    elements = data["SurveyElements"]
    first, source, detail, timer, message = [e["Payload"] for e in elements[:5]]
    for q, name in zip((first, source, detail, timer, message),
                       ("initial", "current", "detail", "clock", "message")):
        q["DataExportTag"] = name
    timer.update(timed_page()[2], QuestionID="QID4")
    message.update(QuestionType="DB", Selector="TB")
    block = elements[-2]["Payload"][0]["BlockElements"]
    rule = dict(QuestionID="QID2", SkipToDestination="QID4")
    if kind == "slider":
        for q, key in [(first, "1"), (source, "4")]:
            q.update(QuestionType="Slider", Selector="HSLIDER", ChoiceOrder=[key],
                     Choices={key: {"Display": "Score"}},
                     Configuration={"CSSliderMin": 0, "CSSliderMax": 10})
        rule.update(ChoiceLocator="q://QID2/ChoiceNumericEntryValue/4", Condition="GreaterThan",
                    Value="${q://QID1/ChoiceNumericEntryValue/1}")
    elif kind == "count":
        source.update(QuestionType="MC", Selector="MAVR", ChoiceOrder=["1", "2"],
                      Choices={"1": {"Display": "Tea"}, "2": {"Display": "Milk"}})
        rule.update(ChoiceLocator="q://QID2/SelectedChoicesCount",
                    Condition="GreaterThanOrEqual", Value="1")
    else:
        source.update(Selector="ML")
        rule.update(ChoiceLocator="q://QID2/ChoiceTextEntryValue",
                    Condition="Displayed", Locator="q://QID2/ChoiceDisplayed")
    rule.setdefault("Locator", rule["ChoiceLocator"])
    block[1]["SkipLogic"] = [rule]
    block.insert(3, {"Type": "Page Break"})
    return data, rule


@pytest.mark.parametrize("kind,values", [
    ("slider", [(4, 3, True), (3, 3, False), (0, 2, False), (3, None, False), (None, 1, False)]),
    ("count", [(["Tea"], None, True), ([], None, False), (None, None, False)]),
    ("display", [("", None, True), ("abc", None, True), (None, None, True)]),
])
def test_jump_to_page_clock(kind, values, tmp_path):
    data, _ = jump(kind)
    report = import_qsf(data)
    row, = report.skips
    assert row["status"] == "compiled", row
    assert row["timer_companion"] == "QID5"
    survey = Survey.from_dict(report.survey.to_dict())
    group = report.page_timers[0]["timer"]["page"]["group"]
    assert survey.question_groups[group] == (3, 3)
    for current, initial, taken in values:
        result = survey.next_question("current", {"current": current, "initial": initial})
        assert result.question_name == ("message" if taken else "detail")
    path = tmp_path / "input.qsf"
    path.write_text(json.dumps(data))
    _, body = invoke(path, tmp_path / "out.ep")
    assert body["data"]["timed_jumps"] == [row]


@pytest.mark.parametrize("kind,change", [
    ("slider", {"Value": "${q://QID1/ChoiceNumericEntryValue/4}"}),
    ("slider", {"Value": "${q://QID1/TotalSum}"}),
    ("slider", {"ChoiceLocator": "q://QID2/ChoiceNumericEntryValue/1"}),
    ("count", {"RightOperand": "2"}), ("count", {"Value": "-1"}),
    ("display", {"Locator": "q://QID1/ChoiceDisplayed"}),
    ("display", {"SkipToDestination": "QID1"}), ("display", {"Value": "text"}),
])
def test_unproven_jumps_remain_for_review(kind, change):
    data, rule = jump(kind)
    rule.update(change)
    assert import_qsf(data).skips[0]["status"] == "review"


def recap():
    data = instrument([("1", "2", "3", "4")])
    elements = data["SurveyElements"]
    gate, left, right, message = [e["Payload"] for e in elements[:4]]
    for q, name in zip((gate, left, right), ("gate", "left", "right")):
        q.update(DataExportTag=name, QuestionType="MC", Selector="SAVR", ChoiceOrder=["1", "2"],
                 Choices={"1": {"Display": "Tea"}, "2": {"Display": "Other"}},
                 Validation={"Settings": {"ForceResponse": "ON", "ForceResponseType": "ON"}})
    for key, q in enumerate((left, right), 1):
        q["Choices"]["2"]["TextEntry"] = "true"
        locator = f"q://QID1/SelectableChoice/{key}"
        test = dict(ChoiceLocator=locator, LeftOperand=locator, LogicType="Question",
                    QuestionID="QID1", Operator="Selected", Type="Expression")
        q["DisplayLogic"] = {"Type": "BooleanExpression", "0": {"Type": "If", "0": test}}
    token = "${q://QID%s/ChoiceGroup/SelectedChoicesTextEntry}"
    text = "Picked <b>" + token % 2 + token % 9 + "</b><span>" + token % 3 + "</span>"
    message.update(DataExportTag="recap", QuestionType="DB", Selector="TB", QuestionText=text)
    block = elements[-2]["Payload"][0]["BlockElements"]
    for i in (3, 1):
        block.insert(i, {"Type": "Page Break"})
    return data, message


def test_complete_recap_keeps_both_submitted_alternatives(tmp_path):
    data, _ = recap()
    report = import_qsf(data)
    record = report.questions[-1]["redundant_choice_pipe"]
    assert record == dict(missing_qid="QID9", gate_qid="QID1", sources={"1": "QID2", "2": "QID3"})
    assert any(d.feature == "RedundantChoicePipe" for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    for name in ("left", "right"):
        for answer, expected in (("Tea", "Tea"), ("Other: mint", "mint")):
            rendered = survey["recap"].render({name: {"answer": answer}})
            assert rendered.question_text == "Picked " + expected
    path = tmp_path / "input.qsf"
    path.write_text(json.dumps(data))
    _, body = invoke(path, tmp_path / "out.ep")
    assert body["data"]["redundant_choice_pipes"][0]["sources"] == record["sources"]


@pytest.mark.parametrize("problem", ["attribute", "word", "duplicate", "optional", "missing", "pending"])
def test_unproved_recaps_keep_the_missing_reference(problem):
    data, message = recap()
    elements = data["SurveyElements"]
    text = message["QuestionText"]
    if problem == "optional":
        elements[0]["Payload"].pop("Validation")
    elif problem == "pending":
        elements[-2]["Payload"][0]["BlockElements"].pop(-2)
    elif problem == "attribute":
        message["QuestionText"] = '<span title="' + text.replace("<b>", "").replace("</b><span>", "") + '">x</span>'
    else:
        key, value = {"word": ("</b>", "or</b>"), "duplicate": ("QID3", "QID2"),
                      "missing": ("QID3", "QID8")}[problem]
        message["QuestionText"] = text.replace(key, value)
    report = import_qsf(data)
    assert not any(r.get("redundant_choice_pipe") for r in report.questions)
    assert any(d.feature == "PipedText" for d in report.diagnostics)


def scored_jump():
    data, rule = jump("slider")
    elements = data["SurveyElements"]
    for index, key, category in [(0, "1", "SC_initial"), (1, "4", "SC_current")]:
        elements[index]["Payload"].update(
            Validation={"Settings": {"ForceResponse": "ON", "Type": "None"}},
            GradingData=[{"ChoiceID": key, "GradeAsWeight": True, "Grades": {category: "1"}}],
        )
    elements[4]["Payload"]["QuestionText"] = "Change $e{gr://SC_current/Score - gr://SC_initial/Score}"
    unused = instrument([("9",)])["SurveyElements"][0]
    unused["Payload"].update(QuestionType="MC", Selector="SAVR", Choices={"1": {"Display": "A"}}, ChoiceOrder=["1"])
    elements.insert(-2, unused)
    elements[-2]["Payload"].append(dict(
        ID="BL_trash", Type="Trash", BlockElements=[{"Type": "Question", "QuestionID": "QID9"}]
    ))
    rule["Value"] = "${q://QID9/TotalSum}"
    return data, rule


def test_timed_slider_recovery_requires_independent_feedback_scores(tmp_path):
    data, rule = scored_jump()
    original = json.dumps(data)
    report = import_qsf(data)
    jump_row, = report.skips
    info = jump_row["slider_difference"]
    assert info["prior_qid"] == "QID1" and info["inferred_from"] == rule["Value"]
    assert any(d.feature == "InferredSliderComparison" for d in report.diagnostics)
    assert json.dumps(data) == original
    survey = Survey.from_dict(report.survey.to_dict())
    assert report.survey.to_dict() == survey.to_dict()
    assert "current.answer - initial.answer" in survey["message"].question_text
    for current, prior, expected in [(2, 1, "message"), (1, 1, "detail"), (1, 2, "detail"), (1, None, "detail")]:
        assert survey.next_question("current", {"current": current, "initial": prior}).question_name == expected
    path = tmp_path / "input.qsf"
    path.write_text(original)
    _, body = invoke(path, tmp_path / "out.ep")
    assert body["data"]["timed_jumps"] == [jump_row]
    rule["Value"] = info["prior_locator"]
    explicit = import_qsf(data)
    assert "inferred_from" not in explicit.skips[0]["slider_difference"]
    assert not any(d.feature == "InferredSliderComparison" for d in explicit.diagnostics)


@pytest.mark.parametrize("change", [
    "unused", "absent", "slider", "swapped", "shared", "weight", "unforced", "label", "range", "operator", "target"
])
def test_ambiguous_slider_feedback_cannot_repair_a_jump(change):
    data, rule = scored_jump()
    elements = data["SurveyElements"]
    first = elements[0]["Payload"]
    if change == "unused":
        elements[-2]["Payload"][-1]["Type"] = "Standard"
    elif change == "absent":
        elements.pop(5)
    elif change == "slider":
        rule["Value"] = "${q://QID1/TotalSum}"
    elif change == "swapped":
        elements[4]["Payload"]["QuestionText"] = "Change $e{gr://SC_initial/Score - gr://SC_current/Score}"
    elif change == "shared":
        elements[2]["Payload"]["GradingData"] = first["GradingData"]
    elif change == "weight":
        first["GradingData"][0]["Grades"]["SC_initial"] = "2"
    elif change == "unforced":
        first["Validation"]["Settings"]["ForceResponse"] = "RequestResponse"
    elif change == "label":
        first["Choices"]["1"]["Display"] = "Other"
    elif change == "range":
        first["Configuration"]["CSSliderMax"] = 5
    elif change == "operator":
        rule["Condition"] = "LessThan"
    else:
        rule["SkipToDestination"] = "QID5"
    report = import_qsf(data)
    assert report.skips[0]["status"] == "review"
    assert "slider_difference" not in report.skips[0]
    assert "$e{" in report.survey["message"].question_text
