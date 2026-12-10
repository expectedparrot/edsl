"""JSON booleans must not become numeric actions through Literal equality."""

import pytest
from pydantic import ValidationError
from edsl import QuestionMultipleChoice, Survey
from edsl.questions.exceptions import QuestionAnswerValidationError
from edsl.questions.question_multiple_choice import create_response_model
from edsl.workflows.live import validate_answers


@pytest.mark.parametrize("value", [True, False])
def test_numeric_choices_reject_boolean_browser_and_model_answers(value):
    question = QuestionMultipleChoice(
        question_name="action", question_text="Choose.", question_options=[0, 1, 2]
    )
    with pytest.raises(ValueError):
        validate_answers(Survey([question]), {"action": value})
    with pytest.raises(QuestionAnswerValidationError):
        question.response_validator.validate({"answer": value})


def test_explicit_boolean_options_and_permissive_values_remain_available():
    model = create_response_model([False, True])
    assert model(answer=True).answer is True
    assert model(answer=False).answer is False
    for value in [0, 1, 0.0, 1.0]:
        with pytest.raises(ValidationError):
            model(answer=value)
    model = create_response_model([0, 1, 2])
    assert model(answer=1.0).answer == 1
    with pytest.raises(ValidationError):
        model(answer=0.5)
    assert create_response_model([0, 1], permissive=True)(answer=True).answer is True
