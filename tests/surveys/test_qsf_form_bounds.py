"""Local inclusive comparisons on text form fields map by choice ID."""

import json

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from edsl.questions.exceptions import QuestionAnswerValidationError
from tests.surveys.test_qsf_native_randomization import instrument
from tests.test_cli_qsf import invoke


def example(force="ON"):
    data = instrument([["form"], ["follow"]])
    source, follow = data["SurveyElements"][:2]
    source["PrimaryAttribute"] = source["Payload"]["QuestionID"] = "QID123"
    data["SurveyElements"][2]["Payload"][0]["BlockElements"][0]["QuestionID"] = "QID123"
    group = {"Type": "If"}
    for index, (cid, relation, value) in enumerate([
        ("4", "Greater", "0"), ("9", "Less", "0"), ("4", "Less", "5.25"),
        ("9", "Greater", "0"), ("4", "Greater", "-1"),
    ]):
        locator = f"q://QID123/ChoiceTextEntryValue/{cid}"
        term = dict(Type="Expression", LogicType="Question", QuestionID="QID123",
                    ChoiceLocator=locator, LeftOperand=locator,
                    Operator=relation + "ThanOrEqual", RightOperand=value)
        if index:
            term["Conjuction"] = "And"
        group[str(index)] = term
    source["Payload"].update(
        Selector="FORM", ChoiceOrder=[9, 1, 4],
        Choices={"1": {"Display": "Name"}, "4": {"Display": "Share"}, "9": {"Display": "Zero"}},
        Validation={"Settings": {"Type": "CustomValidation", "ForceResponse": force,
                    "CustomValidation": {"Logic": {"Type": "BooleanExpression", "0": group}}}},
    )
    follow["Payload"]["QuestionText"] = "Value ${q://QID123/ChoiceTextEntryValue/4} for ${q://QID123/ChoiceTextEntryValue/1}"
    return data, group


def test_limits_by_source_id_round_trip_and_cli(tmp_path):
    data, _ = example()
    report = import_qsf(data)
    assert not any(d.feature == "Validation" for d in report.diagnostics)
    survey = Survey.from_dict(report.survey.to_dict())
    assert survey["form_1"].question_type == "free_text"
    for name, upper in [("form_9", 0), ("form_4", 5.25)]:
        item = survey[name]
        assert item.question_type == "numerical" and (item.min_value, item.max_value) == (0, upper)
        for value in [0, upper]:
            assert item._validate_answer({"answer": value})["answer"] == value
        for value in [-1, upper + 0.01]:
            with pytest.raises(QuestionAnswerValidationError):
                item._validate_answer({"answer": value})
    values = {"form_4": {"answer": 0, "entered_text": "00.00"}, "form_1": {"answer": "Casey"}}
    assert survey["follow"].render(values).question_text == "Value 00.00 for Casey"
    path = tmp_path / "form.qsf"
    path.write_text(json.dumps(data))
    result, output = invoke(path, tmp_path / "survey.ep")
    assert result.exit_code == 0, result.output
    row, = output["data"]["form_bounds"]
    assert row["qid"] == "QID123"
    assert row["form_bounds"] == {
        "9": {"name": "form_9", "min_value": 0, "max_value": 0},
        "4": {"name": "form_4", "min_value": 0, "max_value": 5.25},
    }


@pytest.mark.parametrize("force", ["OFF", "RequestResponse"])
def test_optional_numbers_and_unbounded_text_keep_response_policy(force):
    data, group = example(force)
    del group["4"], group["3"], group["2"]
    report = import_qsf(data)
    assert report.survey["form_4"].max_value is None
    assert report.survey["form_9"].min_value is None
    for name in ["form_4", "form_1", "form_9"]:
        settings = report.humanize_schema["questions"][name]
        assert settings["optional"]
        assert settings.get("request_response", False) == (force == "RequestResponse")


@pytest.mark.parametrize("change", [
    {"Conjuction": "Or"}, {"QuestionIDFromLocator": "QID999"}, {"QuestionIsInLoop": "yes"},
    {"LeftOperand": "q://QID123/ChoiceTextEntryValue/9"}, {"Operator": "LessThan"},
    {"RightOperand": "${e://Field/maximum}"}, {"RightOperand": "-1"}, {"RightOperand": "NaN"},
    {"RightOperand": "0.10000000000000001"}, {"RightOperand": "9007199254740992"},
])
def test_no_partial_or_lossy_translation(change):
    data, group = example()
    group["2"].update(change)
    report = import_qsf(data)
    assert any(d.feature == "Validation" for d in report.diagnostics)
    assert "form_bounds" not in report.questions[0]
    assert all(report.survey[n].question_type == "free_text" for n in report.questions[0]["edsl_names"])


def test_inactive_saved_logic_does_not_restrict_input():
    data, _ = example()
    data["SurveyElements"][0]["Payload"]["Validation"]["Settings"]["Type"] = "None"
    assert import_qsf(data).survey["form_9"].question_type == "free_text"
