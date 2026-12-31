"""Distinguish a display-only form from a deleted response bank."""

from copy import deepcopy
import json

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf, restore_input_rows
from tests.surveys.test_qsf_import import choice_free_passage
from tests.surveys.test_qsf_scale_templates import example
from tests.test_cli_qsf import invoke


def form_source():
    data, raw = choice_free_passage()
    raw.pop("SubSelector", None)
    raw.update(
        QuestionType="TE", Selector="FORM", SearchSource={"AllowFreeResponse": "false"},
        Configuration={"AllowFreeResponse": "false"},
        QuestionText='<p><span style="font-size: 16px;">Debrief</span></p>',
    )
    return data, raw


def test_empty_optional_form_preserves_message_without_collecting_text(tmp_path):
    data, raw = form_source()
    original = deepcopy(data)
    path = tmp_path / "form.qsf"
    path.write_text(json.dumps(data))
    result, receipt = invoke(path, tmp_path / "form.ep")
    assert result.exit_code == 0, result.output
    assert receipt["data"]["forms_without_fields"] == [raw["QuestionID"]]
    report = import_qsf(data)
    assert data == original
    message = Survey.from_dict(report.survey.to_dict()).questions[0]
    assert message.question_type == "survey_message"
    assert message.question_text == "Debrief"
    assert "16px" in report.humanize_schema["survey"]["custom_css"]


@pytest.mark.parametrize("change", [
    {"ChoiceOrder": [1]}, {"Choices": None}, {"SearchSource": {}},
    {"Configuration": {"AllowFreeResponse": "true"}},
    {"SearchSource": {"AllowFreeResponse": "true"}}, {"Validation": {}},
    {"Validation": {"Settings": {"ForceResponse": "ON"}}},
    {"QuestionText": "<iframe src='test'></iframe>Text"},
    {"DynamicChoices": {"Locator": "q://QID8/ChoiceGroup/AllChoices"}},
])
def test_ambiguous_forms_never_become_messages(change):
    data, raw = form_source()
    raw.update(change)
    report = import_qsf(data)
    assert not report.questions[0]["edsl_names"]


def deleted(form=True):
    data = example(True)
    raw = data["SurveyElements"][1]["Payload"]
    raw.pop("Answers")
    raw.pop("AnswerOrder")
    raw.update(
        QuestionType="TE" if form else "MC", Selector="FORM" if form else "SAVR",
        SubSelector=None if form else "TX", QuestionText="Select or describe",
        Validation={"Settings": {"ForceResponse": "OFF" if form else "ON"}},
    )
    return data, raw


@pytest.mark.parametrize("form", [True, False])
def test_deleted_response_banks_are_separate_and_reusable(form, tmp_path):
    data, raw = deleted(form)
    source = tmp_path / "input.qsf"
    source.write_text(json.dumps(data))
    result, receipt = invoke(source, tmp_path / "live.ep", "--include-archived-questions")
    assert result.exit_code == 0, result.output
    assert receipt["data"]["input_templates"] == ["QIDold"]
    archive = json.loads((tmp_path / "live.ep.qsf-report.json").read_text())["archived_questions"]
    template = archive["input_templates"]["QIDold"]
    assert import_qsf(data, include_archived_questions=True).survey.question_names == ["intro"]
    restored = restore_input_rows(template, {"7": "One", "2": "Two"})
    items = restored.survey.questions
    settings = restored.humanize_schema["questions"]
    assert all(settings.get(q.question_name, {}).get("optional", False) == form for q in items)
    assert template == raw
    if form:
        assert [i.question_text for i in items] == ["Select or describe\nOne", "Select or describe\nTwo"]
    else:
        assert items[0].question_options == ["One", "Two"]
    for rows in ({}, {"2": "{{injection}}"}, {"8": "A", "2": "A"}):
        with pytest.raises(ValueError):
            restore_input_rows(template, rows)


@pytest.mark.parametrize("change", [
    {"ChoiceOrder": [9]}, {"DisplayLogic": {"Type": "If"}}, {"RecodeValues": {"7": 2}},
    {"QuestionText": "<img src='file'>Old"}, {"QuestionJS": "alert()"},
])
def test_deleted_dynamic_inputs_need_review(change):
    data, raw = deleted()
    raw.update(change)
    assert not import_qsf(data, include_archived_questions=True).archived_questions.input_templates


def test_empty_deleted_dropdown_retains_only_the_template():
    data, raw = deleted(False)
    raw.pop("SubSelector")
    raw.update(Selector="DL", ChoiceGroupOrder=["cg_1"], ChoiceGroups={
        "cg_1": {"GroupLabel": "Group", "ChoiceGroupOrder": None, "Options": []}
    }, Validation={"Settings": {"Type": "None", "ForceResponse": "OFF", "ForceResponseType": "ON"}})
    result = import_qsf(data, include_archived_questions=True)
    assert result.survey.question_names == ["intro"]
    template = result.archived_questions.input_templates["QIDold"]
    assert template == raw
    restored = restore_input_rows(template, {"3": "Blue", "7": "Red"})
    item, = restored.survey.questions
    assert item.question_options == ["Blue", "Red"]
    assert restored.humanize_schema["questions"][item.question_name]["optional"]
    raw["ChoiceGroups"]["cg_1"]["Options"].append("7")
    assert not import_qsf(data, include_archived_questions=True).archived_questions.input_templates
