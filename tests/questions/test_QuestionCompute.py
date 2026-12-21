import pytest

from edsl import Model, QuestionCompute, Scenario, Survey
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


@pytest.mark.parametrize(
    "value", [["A", "B"], {"k": [1, None]}, "001", 12, 2.5, True, None, [], ""]
)
def test_json_result_keeps_the_value_and_its_type(value):
    question = QuestionCompute(
        question_name="code", question_text="{{ value | tojson }}", result_type="json"
    )
    question = QuestionBase.from_dict(question.to_dict())
    assert question.result_type == "json"
    result = question.answer_question_directly({"value": value})
    assert result["answer"] == value
    assert type(result["answer"]) is type(value)
    assert result["comment"] is None


@pytest.mark.parametrize("value", ["not json", "", "NaN", "[1, Infinity]"])
def test_json_result_reports_invalid_json(value):
    question = QuestionCompute(
        question_name="code", question_text="{{ value }}", result_type="json"
    )
    result = question.answer_question_directly({"value": value})
    assert result["answer"] == "{{ value }}"
    assert "Error during computation" in result["comment"]


def test_json_result_can_be_indexed_by_a_later_question():
    survey = Survey(
        [
            QuestionCompute(
                question_name="eligible",
                question_text="{{ scenario.arms | tojson }}",
                result_type="json",
            ),
            QuestionCompute(
                question_name="first",
                question_text="{{ eligible.answer[0] }}",
                result_type="text",
            ),
        ]
    )
    results = (
        survey.by(Scenario({"arms": ["A", "B"]}))
        .by(Model("test", canned_response="unused"))
        .run(
            disable_remote_inference=True,
            disable_remote_cache=True,
            cache=False,
            stop_on_exception=True,
        )
    )
    assert results.select("answer.eligible", "answer.first").to_list() == [
        (["A", "B"], "A")
    ]
