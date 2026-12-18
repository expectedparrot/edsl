"""Single-scale side-by-side routing and optional descriptions."""

from copy import deepcopy

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument
from tests.surveys.test_qsf_panel_inputs import section_source
from tests.surveys.test_qsf_side_by_side import table
from tests.surveys.test_qsf_stratified_allocation import exposure_route


def scale_source():
    data = instrument([("1",), ("2",), ("3", "4")])
    elements = data["SurveyElements"]
    _, raw, col = table()
    raw["Choices"]["6"]["Display"] = "Rate ${q://QID1/ChoiceTextEntryValue}"
    raw["Randomization"] = dict(Type="All")
    elements[1]["Payload"] = raw
    for i, (kind, option) in enumerate([("SelectedAnswerCount", "1"), ("SelectableAnswer", "7")]):
        locator = f"q://QID2%234/{kind}/{option}"
        test = dict(Type="Expression", LogicType="Question", QuestionID="QID2",
                    QuestionIDFromLocator="QID2#4", ChoiceLocator=locator, LeftOperand=locator,
                    Operator="Selected" if i else "EqualTo")
        if not i:
            test["RightOperand"] = "2"
        elements[i + 2]["Payload"]["DisplayLogic"] = {
            "Type": "BooleanExpression", "0": {"Type": "If", "0": test},
        }
    return data


def test_answer_counts_use_column_and_row_keys_after_shuffle():
    data = scale_source()
    report = import_qsf(data)
    assert not any(d.feature in ("DisplayLogic", "PipedText") for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    first, scale, yes, no = survey.question_names
    native = survey[scale]
    assert native.randomize_items and native.question_items == ["row_6", "row_3"]
    assert native.render({first: {"answer": "Pat {{ literal }}"}}).item_labels["row_6"] == "Rate Pat {{ literal }}"
    for a, b, expected in [
        ("Always", "Always", yes), ("Never", "Always", no), ("Always", "Never", no),
    ]:
        answers = {first: "Pat", scale: {"row_3": a, "row_6": b}}
        assert exposure_route(survey, answers) == [first, scale, expected]


@pytest.mark.parametrize("fault", ["column", "answer", "left", "hidden", "loop", "count"])
def test_unproven_locator_cannot_drive_a_column_rule(fault):
    data = scale_source()
    test = data["SurveyElements"][2]["Payload"]["DisplayLogic"]["0"]["0"]
    if fault == "column":
        test["QuestionIDFromLocator"] = "QID2#3"
    elif fault == "answer":
        test["ChoiceLocator"] = test["LeftOperand"] = "q://QID2%234/SelectedAnswerCount/99"
    elif fault == "left":
        test["LeftOperand"] = "q://QID2%235/SelectedAnswerCount/1"
    elif fault == "hidden":
        test["_HiddenExpression"] = True
    elif fault == "loop":
        test["QuestionIsInLoop"] = "yes"
    else:
        test["RightOperand"] = "2.3"
    assert any(d.feature == "DisplayLogic" and d.source_id == "QID3" for d in import_qsf(data).diagnostics)


@pytest.mark.parametrize("archive", [False, True])
def test_optional_descriptions_are_bound_to_row_ids(archive):
    data, raw, col = table()
    raw["Choices"]["6"]["TextEntry"] = "true"
    raw["Validation"] = {"Settings": {"ForceResponse": "OFF"}}
    if archive:
        data["SurveyElements"][2]["Payload"][0]["BlockElements"].pop()
    original = deepcopy(data)
    r = import_qsf(data, include_archived_questions=archive)
    bank = r.archived_questions if archive else r
    assert data == original
    record, = [row for row in bank.questions if row["qid"] == "QID2"]
    assert set(record["row_text_questions"]) == {"6"}
    name = record["row_text_questions"]["6"]
    configs = bank.humanize_schema["questions"]
    assert configs["feedback"]["row_text_questions"] == {"Second": name}
    assert configs[name]["optional"]
    assert bank.survey.get_question_group("feedback") == bank.survey.get_question_group(name)
    assert bank.survey[name].question_type == "free_text"
    raw["Choices"]["6"]["TextEntryForceResponse"] = True
    rejected = import_qsf(data, include_archived_questions=archive)
    assert not (rejected.archived_questions if archive else rejected).side_by_side


def test_archived_alternate_caption_is_preserved_without_overwriting_the_source():
    data, raw, _ = table()
    data["SurveyEntry"]["SurveyLanguage"] = "EN-GB"
    data["SurveyElements"][2]["Payload"][0]["BlockElements"].pop()
    raw["Language"] = {"EN": {"Choices": {"6": {"Display": "Another"}}}}
    bank = import_qsf(data, include_archived_questions=True).archived_questions
    assert bank.questions[0]["archived_row_translations"] == raw["Language"]
    assert bank.survey["feedback"].question_items[0] == "Second"
    data["SurveyEntry"]["SurveyLanguage"] = "EN"
    assert not import_qsf(data, include_archived_questions=True).archived_questions.side_by_side


def test_existing_session_is_a_provider_requirement_only_at_whole_survey_entry():
    data = section_source(whole=True)
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    flow[0]["Options"]["loadExistingSession"] = True
    r = import_qsf(data)
    gate, = [a for a in r.assignments if a["kind"] == "panel_section"]
    assert gate["terminal"] and gate["load_existing_session"]
    assert any(d.feature == "PanelSession" for d in r.diagnostics)
    assert r.survey[gate["question"]].answer_question_directly({"scenario": {}})["answer"] == -1
    flow.insert(0, flow[0]["Flow"].pop(0))
    assert not any(a["kind"] == "panel_section" for a in import_qsf(data).assignments)
