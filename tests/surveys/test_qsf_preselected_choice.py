import pytest

from edsl import Model, Survey
from edsl.coop.coop_humanize_schema import (
    validate_humanize_schema,
    HumanizeSchemaValidationError,
)
from edsl.interop.qsf import import_qsf
from tests.surveys.test_qsf_import import instrument


@pytest.mark.parametrize("required", [True, False])
def test_authored_choice_id_sets_editable_start_and_model_cue(tmp_path, required):
    data = instrument()
    raw = data["SurveyElements"][1]["Payload"]
    raw["DefaultChoices"] = {"3": {"Selected": True}}
    raw["Validation"] = {
        "Settings": {"Type": "None", "ForceResponse": "ON" if required else "OFF"}
    }
    result = import_qsf(data)
    schema = result.humanize_schema
    assert schema["questions"]["consent"] == {
        "preselected_option": "Non",
        "optional": not required,
    }
    path = tmp_path / "study.ep"
    result.survey.git.save(path)
    survey = Survey.git.load(path, sync_coop=False)
    validate_humanize_schema(survey, schema)
    with pytest.raises(HumanizeSchemaValidationError):
        validate_humanize_schema(
            survey, {"questions": {"consent": {"preselected_option": "Absent"}}}
        )
    assert not any(d.feature == "DefaultChoices" for d in result.diagnostics)
    prompts = []

    def respond(user_prompt, system_prompt, files_list):
        prompts.append(user_prompt)
        return '"Oui"' if "Participer" in user_prompt else "merci"

    record = survey.by(Model("test", func=respond)).run(
        disable_remote_inference=True, disable_remote_cache=True, cache=False
    )[0]
    assert "initially selected option is: Non" in prompts[0]
    assert record.answer["consent"] == "Oui"


@pytest.mark.parametrize(
    "defaults",
    [
        {"7": {"Selected": False}},
        {"9": {"Selected": True}},
        {"7": {"Selected": True}, "3": {"Selected": True}},
        {"3": {"Selected": True, "Text": "other"}},
    ],
)
def test_unknown_or_ambiguous_defaults_still_require_review(defaults):
    data = instrument()
    data["SurveyElements"][1]["Payload"]["DefaultChoices"] = defaults
    result = import_qsf(data)
    assert "consent" not in result.humanize_schema["questions"]
    assert any(d.feature == "DefaultChoices" for d in result.diagnostics)
