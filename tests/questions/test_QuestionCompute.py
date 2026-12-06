import pytest

from edsl import QuestionCompute
from edsl.questions import QuestionBase
from edsl.questions.exceptions import QuestionCreationValidationError


@pytest.mark.parametrize(
    "value", ["hello", "1", "0", "001", " 1 ", "", "   ", "text\n"]
)
def test_text_result_preserves_rendered_value(value):
    question = QuestionCompute(
        question_name="code", question_text="{{ value }}", result_type="text"
    )

    for restored in (
        question,
        QuestionBase.from_dict(question.to_dict()),
        question.duplicate(),
    ):
        result = restored.answer_question_directly({"value": value})
        assert result == {"answer": value, "comment": None, "generated_tokens": None}
        assert isinstance(result["answer"], str)


@pytest.mark.parametrize(
    "value, expected",
    [("001", 1), (" 1 ", 1), ("2.5", 2.5), (" hello ", "hello"), ("", "")],
)
def test_default_result_keeps_numeric_conversion(value, expected):
    question = QuestionCompute(question_name="code", question_text="{{ value }}")
    assert "result_type" not in question.to_dict()
    result = question.answer_question_directly({"value": value})
    assert result["answer"] == expected
    assert type(result["answer"]) is type(expected)
    assert result["comment"] is None


@pytest.mark.parametrize("result_type", ["number", "string", "", None, 1])
def test_invalid_result_type_is_rejected(result_type):
    with pytest.raises(QuestionCreationValidationError, match="result_type"):
        QuestionCompute(
            question_name="code", question_text="{{ value }}", result_type=result_type
        )


def test_text_result_renders_nested_scenario_templates():
    question = QuestionCompute(
        question_name="code", question_text="{{ scenario.label }}", result_type="text"
    )
    result = question.answer_question_directly(
        {"label": " {{ scenario.value }} ", "value": "001"}
    )
    assert result["answer"] == " 001 "
