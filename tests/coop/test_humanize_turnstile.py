import pytest

from edsl import QuestionFreeText, Survey, SurveyMessage
from edsl.coop.coop_humanize_schema import HumanizeSchema, validate_humanize_schema
from edsl.coop.exceptions import HumanizeSchemaValidationError


def test_turnstile_is_an_optional_humanize_setting_for_messages():
    survey = Survey(
        [
            SurveyMessage(question_name="verify", question_text="Please verify."),
            QuestionFreeText(question_name="text", question_text="Your thoughts?"),
        ]
    )
    schema = {"questions": {"verify": {"human_verification": "turnstile"}}}
    original = survey.to_dict()
    validate_humanize_schema(survey=survey, humanize_schema=schema)
    assert (
        HumanizeSchema.model_validate(schema).questions["verify"].human_verification
        == "turnstile"
    )
    assert survey.to_dict() == original
    for name, provider in [("verify", "unknown"), ("text", "turnstile")]:
        with pytest.raises(HumanizeSchemaValidationError):
            validate_humanize_schema(
                survey=survey,
                humanize_schema={"questions": {name: {"human_verification": provider}}},
            )
