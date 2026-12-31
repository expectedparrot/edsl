"""A provider issues the code. The message has no answer control or saved secret."""

import json

import pytest

from edsl import Survey
from edsl.coop.coop_humanize_schema import HumanizeSchemaValidationError, validate_humanize_schema
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_text_piping import source
from tests.test_cli_qsf import invoke

FRAME = '<iframe src="https://www.TurkPrime.com/TakeLaunchedSurvey/DynamicKey" width="100%" height="200"></iframe>'
PROMPT = 'Enter the <strong>completion code</strong> below.<br>\n'


def draft(kind, frame=FRAME):
    data, _, raw = source()
    raw.clear()
    raw.update(QuestionID="QID2", DataExportTag="feedback", QuestionType=kind,
               Selector="SAVR" if kind == "MC" else "TB", Choices=[], ChoiceOrder=[],
               QuestionText=PROMPT + frame, QuestionText_Unsafe="Retired code",
               Validation={"Settings": {"Type": "None", "ForceResponse": "OFF"}})
    return data, raw


@pytest.mark.parametrize("kind", ["DB", "MC"])
def test_completion_widget_is_a_message(tmp_path, kind):
    data, _ = draft(kind, FRAME if kind == "DB" else FRAME.replace('"', "'"))
    before = json.dumps(data)
    report = import_qsf(data)
    assert json.dumps(data) == before
    saved = Survey.from_dict(report.survey.to_dict())
    validate_humanize_schema(saved, report.humanize_schema)
    assert saved["feedback"].question_type == "survey_message"
    assert saved["feedback"].question_text == "Enter the completion code below."
    assert report.completion_code_providers == {"feedback": "turkprime"}
    config = report.humanize_schema["questions"]["feedback"]
    assert config["completion_code_provider"] == "turkprime"
    assert {"tag": "strong", "children": ["completion code"]} in config["prompt_content"]
    for token in ("DynamicKey", "Retired code", "iframe"):
        assert token not in json.dumps(config)
        assert token not in json.dumps(saved.to_dict())
    assert any(d.feature == "CompletionCodeEditorDraft" for d in report.diagnostics)
    assert not any(d.feature == "Media" for d in report.diagnostics)
    path = tmp_path / "source.qsf"
    path.write_text(before)
    result, receipt = invoke(path, tmp_path / "study.ep")
    assert result.exit_code == 0, result.output
    assert receipt["data"]["completion_code_providers"] == {"feedback": "turkprime"}
    for bad in ("https://example.org", "unknown", {"src": "https://example.org"}):
        with pytest.raises(HumanizeSchemaValidationError):
            validate_humanize_schema(saved, {"questions": {"feedback": {"completion_code_provider": bad}}})


def test_current_provider_host_has_the_same_mapping():
    data, _ = draft("DB", FRAME.replace("www.TurkPrime.com", "app.cloudresearch.com"))
    assert import_qsf(data).completion_code_providers == {"feedback": "turkprime"}


@pytest.mark.parametrize("frame", [
    FRAME + FRAME, FRAME + "extra instructions", FRAME.replace("https:", "http:"),
    FRAME.replace("com/", "com.example.org/"), FRAME.replace("DynamicKey", "DynamicKey?user=1"),
    FRAME.replace("iframe ", 'iframe onload="x" '), FRAME.replace("200", "0"),
    '<img src="a">' + FRAME, "{{ inputs }}" + FRAME,
])
def test_other_markup_never_becomes_a_provider_frame(frame):
    data, _ = draft("DB", frame)
    report = import_qsf(data)
    assert not report.completion_code_providers
    assert any(d.feature == ("Template" if "{{" in frame else "Media") for d in report.diagnostics)


@pytest.mark.parametrize("case", ["forced", "choices", "dynamic", "editor_only"])
def test_do_not_replace_an_answer_or_guess_from_the_editor(case):
    data, raw = draft("MC")
    if case == "forced":
        raw["Validation"]["Settings"]["ForceResponse"] = "ON"
    elif case == "choices":
        raw.update(Choices={"1": {"Display": "Yes"}, "2": {"Display": "No"}}, ChoiceOrder=["1", "2"])
    elif case == "dynamic":
        raw["DynamicChoices"] = {"Type": "Dynamic"}
    else:
        raw.update(QuestionText="Plain", QuestionText_Unsafe=PROMPT + FRAME)
    assert not import_qsf(data).completion_code_providers
