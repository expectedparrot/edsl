import pytest

from edsl import Survey
from edsl.coop.coop_humanize_schema import HumanizeSchemaValidationError, validate_humanize_schema
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_import import instrument


def test_reminders_share_source_page_and_preserve_existing_settings(tmp_path):
    data = instrument()
    follow, choice, blocks, _ = data["SurveyElements"]
    del blocks["Payload"][0]["BlockElements"][0]["SkipLogic"]
    del blocks["Payload"][0]["BlockElements"][1]
    choice["Payload"]["DefaultChoices"] = {"3": {"Selected": True}}
    for element in (choice, follow):
        element["Payload"]["Validation"] = {"Settings": {"ForceResponse": "RequestResponse"}}
    report = import_qsf(data)
    schema = report.humanize_schema
    assert schema["survey"]["presentation"] == "group"
    assert list(report.survey.question_groups.values()) == [(0, 1)]
    assert schema["questions"]["consent"] == {
        "optional": True, "request_response": True, "preselected_option": "Non",
    }
    assert schema["questions"]["feedback"] == {"optional": True, "request_response": True}
    path = tmp_path / "survey.ep"
    report.survey.git.save(path)
    restored = Survey.git.load(path, sync_coop=False)
    validate_humanize_schema(restored, schema)
    schema["questions"]["feedback"]["optional"] = False
    with pytest.raises(HumanizeSchemaValidationError):
        validate_humanize_schema(restored, schema)


def test_automatic_page_size_applies_before_native_expansion():
    data = instrument()
    follow, choice, blocks, _ = data["SurveyElements"]
    del blocks["Payload"][0]["BlockElements"][0]["SkipLogic"]
    del blocks["Payload"][0]["BlockElements"][1]
    data["SurveyElements"].append({"Element": "SO", "Payload": {"QuestionsPerPage": "1"}})
    choice["Payload"]["Validation"] = {"Settings": {"ForceResponse": "RequestResponse"}}
    report = import_qsf(data)
    assert sorted(report.survey.question_groups.values()) == [(0, 0), (1, 1)]
    assert report.humanize_schema["survey"]["presentation"] == "group"
