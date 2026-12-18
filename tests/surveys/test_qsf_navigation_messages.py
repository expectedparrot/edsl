"""A next-page instruction without answer slots must retain its place in the flow."""

import json

import pytest

from edsl import Survey
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_native_randomization import instrument


def repeated():
    data = instrument([["first"], ["second"], ["response"]])
    for i, e in enumerate(data["SurveyElements"][:2]):
        text = "Read the map. Press &gt;&gt; to continue."
        if i:
            text = '<font face="Arial, Helvetica">Read the map.</font><br> Press &gt;&gt; to continue.'
        e["Payload"].update(
            QuestionType="MC", Selector="SAHR", SubSelector="TX", QuestionText=text,
            QuestionText_Unsafe="Please choose", Choices=[], ChoiceOrder=[],
            Validation={"Settings": {"Type": "None", "ForceResponse": "ON" if i else "OFF"}},
            RecodeValues={"8": "1"}, VariableNaming={"8": "Old option"},
        )
    return data


def test_navigation_messages_preserve_active_prompt_and_settings(tmp_path):
    from tests.test_cli_qsf import invoke

    data = repeated()
    original = json.dumps(data)
    report = import_qsf(data)
    assert json.dumps(data) == original
    restored = Survey.from_dict(report.survey.to_dict())
    assert restored.question_names == ["first", "second", "response"]
    for name in ("first", "second"):
        assert restored[name].question_type == "survey_message"
        assert " ".join(restored[name].question_text.split()) == "Read the map. Press >> to continue."
        assert "Old option" not in str(restored[name].to_dict())
    assert "Arial" in report.humanize_schema["survey"]["custom_css"]
    source = tmp_path / "navigation.qsf"
    source.write_text(original)
    result, envelope = invoke(source, tmp_path / "navigation.ep")
    assert result.exit_code == 0, result.output
    first, second = envelope["data"]["navigation_messages"]
    assert first["force_response"] is False
    assert second == dict(
        source_id="QIDsecond", target="second", kind="navigation_message",
        optional_source="QIDfirst", force_response=True, unused_recodes={"8": "1"},
    )


@pytest.mark.parametrize("fault", [
    "required_only", "different", "no_instruction", "default", "display", "pipe", "validation",
    "active_draft", "provider", "missing_order", "missing_bank", "dynamic", "reference", "scored",
])
def test_empty_multiple_choice_does_not_imply_a_message(fault):
    data = repeated()
    first, second, last = [e["Payload"] for e in data["SurveyElements"][:3]]
    if fault == "required_only":
        first["Validation"]["Settings"]["ForceResponse"] = "ON"
    elif fault == "different":
        first["QuestionText"] = "Another map. Press &gt;&gt; to continue."
    elif fault == "no_instruction":
        first["QuestionText"] = second["QuestionText"] = "Which map?"
    elif fault == "default":
        second["DefaultChoices"] = {"8": {"Value": "1"}}
    elif fault == "display":
        second["ChoiceDisplayLogic"] = {"8": {"Type": "BooleanExpression"}}
    elif fault == "pipe":
        second["QuestionText"] += " ${e://Field/name}"
    elif fault == "validation":
        second["Validation"]["Settings"]["Type"] = "CustomValidation"
    elif fault == "active_draft":
        second["QuestionText_Unsafe"] = "<script>doSomething()</script>"
    elif fault == "provider":
        second["QuestionText"] = '<iframe src="https://example.org"></iframe>' + second["QuestionText"]
    elif fault == "missing_order":
        del second["ChoiceOrder"]
    elif fault == "missing_bank":
        del second["Choices"]
    elif fault == "dynamic":
        second["DynamicChoices"] = {"Type": "Dynamic", "Locator": "q://QIDfirst/ChoiceGroup/SelectedChoices"}
    elif fault == "reference":
        last["QuestionText"] = "${q://QIDsecond/ChoiceGroup/SelectedChoices}"
    else:
        data["SurveyElements"].append(dict(Element="SCO", PrimaryAttribute="Scoring", Payload={"QIDsecond": {}}))
    report = import_qsf(data)
    assert "second" not in report.survey.question_names
    assert not any(a.get("kind") == "navigation_message" for a in report.assignments)
