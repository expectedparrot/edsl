import pytest

from edsl import Survey
from edsl.coop.coop_humanize_schema import (
    DrillDownFormat,
    HumanizeSchemaValidationError,
    validate_humanize_schema,
)
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_import import instrument


def source(required=True):
    data = instrument()
    block = data["SurveyElements"][2]["Payload"][0]
    del block["BlockElements"][0]["SkipLogic"]
    raw = data["SurveyElements"][1]["Payload"]
    raw.update(
        QuestionType="DD",
        Selector="DL",
        ChoiceOrder=["7", "3"],
        Choices={"7": {"Display": "Region"}, "3": {"Display": "Town"}},
        Answers=[
            {"Display": label}
            for label in ("East", "East ~ Center", "West", "West ~ Center")
        ],
        AnswerMap={"0": {"1": None}, "2": {"3": None}},
        Validation={"Settings": {"ForceResponse": "ON" if required else "OFF"}},
    )
    return data


@pytest.mark.parametrize("required", [True, False])
def test_export_codes_and_selectable_prefixes_survive_round_trip(required, tmp_path):
    result = import_qsf(source(required))
    schema = result.humanize_schema
    survey = result.survey
    path = tmp_path / "town.ep"
    survey.git.save(path)
    restored = Survey.git.load(path, sync_coop=False)
    validate_humanize_schema(restored, schema)
    entry = schema["questions"]["consent"]
    fmt = DrillDownFormat.model_validate(entry["format"])
    assert fmt.levels == ["Region", "Town"]
    assert entry["optional"] is not required
    assert restored["consent"].question_options == (
        ["East ~ Center", "West ~ Center"]
        if required
        else ["East", "East ~ Center", "West", "West ~ Center"]
    )
    assert fmt.export_values("East ~ Center") == {"consent_7": "0", "consent_3": "1"}
    assert fmt.export_values("West") == {"consent_7": "2", "consent_3": None}
    assert fmt.export_values(None) == {"consent_7": None, "consent_3": None}
    del entry["format"]["source"]["codes"]["East"]
    with pytest.raises(HumanizeSchemaValidationError):
        validate_humanize_schema(restored, schema)


@pytest.mark.parametrize(
    "changes",
    [
        {"AnswerMap": {}},
        {"AnswerMap": {"0": {"3": None}, "2": {"1": None}}},
        {"AnswerMap": {"0": {"1": None}}},
        {"RecodeValues": {"0": "100"}},
    ],
)
def test_unavailable_or_inconsistent_tree_stays_unmapped(changes):
    data = source()
    data["SurveyElements"][1]["Payload"].update(changes)
    result = import_qsf(data)
    assert not result.drill_down_settings
    assert "consent" not in result.survey.question_names


def test_formatted_prompt_converts_literal_rgb_to_scoped_css():
    data = source()
    data["SurveyElements"][1]["Payload"]["QuestionText"] = (
        '<span style="color: rgb(51, 0, 255);">Where?</span>'
    )
    result = import_qsf(data)
    assert "color: #3300ff;" in result.humanize_schema["survey"]["custom_css"]
    assert result.survey["consent"].question_text == "Where?"
