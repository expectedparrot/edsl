"""A display-only choice stem may refer to a real field or submitted text."""

import json
from copy import deepcopy

from click.testing import CliRunner
import pytest

from edsl import Survey
from edsl.__main__ import app
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument, randomizer
from tests.surveys.test_qsf_text_piping import source, PIPE


def passage(archived=False):
    data = instrument(groups=(("read",), ("after",)))
    stem = data["SurveyElements"][0]["Payload"]
    stem.update(
        QuestionType="MC", Selector="SAVR", SubSelector="TX", Choices=[], ChoiceOrder=[],
        QuestionText="Consider <u><strong>${e://Field/subject}</strong></u> before continuing.",
        Validation={"Settings": {"ForceResponseType": "ON"}},
    )
    flow = data["SurveyElements"][-1]["Payload"]["Flow"]
    if archived:
        flow.pop(0)
    else:
        flow.insert(0, randomizer([
            {"Type": "EmbeddedData", "EmbeddedData": [
                {"Field": "subject", "Value": value, "VariableType": "String"},
            ]} for value in ("days", "nights")
        ], SubSet=1, EvenPresentation=True))
    return data


@pytest.mark.parametrize("archived", [False, True])
def test_scenario_passage_keeps_its_source_and_presentation(archived):
    data = passage(archived)
    original = deepcopy(data)
    report = import_qsf(data, include_archived_questions=True)
    assert data == original
    if archived:
        assert "read" not in report.survey.question_names
        bank = report.archived_questions
    else:
        assert report.scenario_list_method == "balanced"
        assert [r["subject"] for r in report.scenario_list] == ["days", "nights"]
        bank = report
    assert bank.questions[0]["passage_fields"] == ["subject"]
    item = Survey.from_dict(bank.survey.to_dict())["read"]
    assert item.question_type == "survey_message"
    assert item.answer_question_directly()["answer"] == "continued"
    assert "text-decoration: underline" in bank.humanize_schema["survey"]["custom_css"]
    for value in ("days", "nights"):
        assert f"**{value}**" in item.render({"scenario": {"subject": value}}).question_text


def test_submitted_text_is_bound_before_emphasis():
    data, _, raw = source()
    raw.update(
        QuestionType="MC", Selector="SAVR", Choices=[],
        QuestionText=f"<p>Read <b>{PIPE}</b></p><p>Again {PIPE}</p>",
    )
    report = import_qsf(data)
    first, message = report.survey.question_names
    item = report.survey[message]
    assert item.question_type == "survey_message"
    answer = "{{ untouched }}"
    rendered = item.render({first: {"answer": answer}, "untouched": "wrong"})
    assert rendered.question_text.count(answer) == 2
    assert "wrong" not in rendered.question_text


@pytest.mark.parametrize("change", [
    {"Validation": {"Settings": {"ForceResponse": "ON"}}},
    {"QuestionText": "<b title='${e://Field/subject}'>Text</b>"},
    {"QuestionText": "Read ${e://Field/subject} and ${e://Field/missing}"},
    {"QuestionText": "Read ${e://Field/subject} and {{ scenario.secret }}"},
    {"DynamicChoices": {"Locator": "q://QID1/ChoiceGroup/SelectedChoices"}},
    {"ChoiceOrder": [1]},
    {"Configuration": {"InputWidth": "invalid"}},
])
def test_ambiguous_passages_still_require_review(change):
    data = passage()
    data["SurveyElements"][0]["Payload"].update(change)
    result = import_qsf(data)
    assert not result.questions[0]["edsl_names"]


def test_cli_names_the_inputs_for_reusable_archived_messages(tmp_path):
    src = tmp_path / "input.qsf"
    src.write_text(json.dumps(passage(archived=True)))
    result = CliRunner().invoke(app, [
        "surveys", "import-qsf", str(src), "--include-archived-questions",
        "--output", str(tmp_path / "study.ep"),
    ])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["data"]["archived_passage_fields"] == {"read": ["subject"]}
