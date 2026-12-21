import pytest
from edsl.questions.exceptions import (
    QuestionAnswerValidationError,
)
from edsl.questions import Settings
from edsl.questions import QuestionBase
from edsl.questions import QuestionMultipleChoice


def test_QuestionMultipleChoice_main():
    # main()
    pass


valid_question = {
    "question_text": "How are you?",
    "question_options": ["OK", "Bad"],
    "question_name": "how_are_you",
}


def test_QuestionMultipleChoice_construction():
    """Test QuestionMultipleChoice construction."""

    q = QuestionMultipleChoice(**valid_question)
    assert isinstance(q, QuestionMultipleChoice)
    assert q.question_name == valid_question["question_name"]
    assert q.question_text == valid_question["question_text"]
    assert q.question_options == valid_question["question_options"]

    assert q.data == valid_question

    # should raise an exception if question_text is missing
    invalid_question = valid_question.copy()
    invalid_question.pop("question_text")
    with pytest.raises(Exception):
        QuestionMultipleChoice(**invalid_question)

    # should raise an exception if question_text is empty
    invalid_question = valid_question.copy()
    invalid_question.update({"question_text": ""})
    with pytest.raises(Exception):
        QuestionMultipleChoice(**invalid_question)

    # should raise an exception if question_text is too long
    # invalid_question = valid_question.copy()
    # invalid_question.update({"question_text": "a" * (Settings.MAX_QUESTION_LENGTH + 1)})
    # with pytest.raises(Exception):
    #     QuestionMultipleChoice(**invalid_question)

    # should raise an exception if question_options is missing
    invalid_question = valid_question.copy()
    invalid_question.pop("question_options")
    with pytest.raises(Exception):
        QuestionMultipleChoice(**invalid_question)

    # should raise an exception if question_options is empty
    invalid_question = valid_question.copy()
    invalid_question.update({"question_options": []})
    with pytest.raises(Exception):
        QuestionMultipleChoice(**invalid_question)
    # a single option is valid
    single_option_question = valid_question.copy()
    single_option_question.update({"question_options": ["OK"]})
    assert QuestionMultipleChoice(**single_option_question).question_options == ["OK"]
    # or has duplicates
    invalid_question.update({"question_options": ["OK", "OK"]})
    with pytest.raises(Exception):
        QuestionMultipleChoice(**invalid_question)
    # or too many items
    # invalid_question.update(
    #     {
    #         "question_options": [
    #             str(uuid.uuid4()) for _ in range(Settings.MAX_NUM_OPTIONS + 1)
    #         ]
    #     }
    # )
    # with pytest.raises(Exception):
    #     QuestionMultipleChoice(**invalid_question)
    # or not of type list of strings
    # invalid_question.update({"question_options": ["OK", 2]})
    # with pytest.raises(Exception):
    #     QuestionMultipleChoice(**invalid_question)
    invalid_question.update({"question_options": ["OK", ""]})
    with pytest.raises(Exception):
        QuestionMultipleChoice(**invalid_question)

    invalid_question.update({"question_options": {"OK": "OK", "BAD": "BAD"}})
    with pytest.raises(Exception):
        QuestionMultipleChoice(**invalid_question)

    # should raise an exception if unexpected attribute is present
    invalid_question = valid_question.copy()
    invalid_question.update({"unexpected_attribute": "unexpected_attribute"})
    with pytest.raises(Exception):
        QuestionMultipleChoice(**invalid_question)

    # should raise an exception if question_name is a Python keyword
    invalid_question = valid_question.copy()
    invalid_question.update({"question_name": "for"})
    with pytest.raises(Exception):
        QuestionMultipleChoice(**invalid_question)
    invalid_question.update({"question_name": "!x12889"})
    with pytest.raises(Exception):
        QuestionMultipleChoice(**invalid_question)


def test_QuestionMultipleChoice_serialization():
    """Test QuestionMultipleChoice serialization."""

    # serialization should add a "type" attribute
    q = QuestionMultipleChoice(**valid_question)
    print(q.to_dict())
    assert {
        "question_name": "how_are_you",
        "question_text": "How are you?",
        "question_options": ["OK", "Bad"],
        "question_type": "multiple_choice",
    }.items() <= q.to_dict().items()

    # deserialization should return a QuestionMultipleChoiceEnhanced object
    q_lazarus = QuestionBase.from_dict(q.to_dict())
    assert isinstance(q_lazarus, QuestionMultipleChoice)
    assert type(q) == type(q_lazarus)
    assert repr(q) == repr(q_lazarus)

    # serialization from bad data should raise an exception
    with pytest.raises(Exception):
        QuestionBase.from_dict({"type": "multiple_choice"})
    with pytest.raises(Exception):
        QuestionBase.from_dict({"type": "multiple_choice", "question_text": 1})
    with pytest.raises(Exception):
        QuestionBase.from_dict({"type": "multiple_choice", "question_text": ""})
    with pytest.raises(Exception):
        QuestionBase.from_dict(
            {
                "type": "multiple_choice",
                "question_text": "a" * (Settings.MAX_QUESTION_LENGTH + 1),
            }
        )
    with pytest.raises(Exception):
        QuestionBase.from_dict(
            {
                "type": "multiple_choice",
                "question_text": "How are you?",
                "question_options": [],
            }
        )


def test_QuestionMultipleChoice_answers():
    q = QuestionMultipleChoice(**valid_question)
    llm_response_valid1 = {"answer": "OK", "comment": "I'm good"}
    llm_response_valid2 = {"answer": "Bad"}
    llm_response_invalid1 = {"comment": "I'm good"}

    # LLM response is required to have an answer key, but is flexible otherwise
    # q._validate_response(llm_response_valid1)
    # q._validate_response(llm_response_valid2)
    # with pytest.raises(QuestionResponseValidationError):
    #     q._validate_response(llm_response_invalid1)

    # # answer must be an integer or interpretable as integer
    # q._validate_answer({"answer": "Good"})
    # # TODO: should the following three be allowed?
    # q._validate_answer({"answer": "Good"})
    # q._validate_answer({"answer": True})
    # q._validate_answer({"answer": 0, "comment": "I'm good"})
    # # answer value required
    with pytest.raises(QuestionAnswerValidationError):
        q._validate_answer({"answer": None})
    # answer must be in range of question_options
    # with pytest.raises(QuestionAnswerValidationError):
    #    q._validate_answer({"answer": "2"})
    # answer can't be a random string
    with pytest.raises(QuestionAnswerValidationError):
        q._validate_answer({"answer": "asdf"})
    with pytest.raises(QuestionAnswerValidationError):
        q._validate_answer({"answer": [0, 1]})
    with pytest.raises(QuestionAnswerValidationError):
        q._validate_answer({"answer": {"answer": 0}})


def test_permissive():
    q = QuestionMultipleChoice(**valid_question | {"permissive": True})
    q._validate_answer({"answer": "Poop"})


def test_instructions_overrride():
    q = QuestionMultipleChoice(**valid_question)
    assert q.answering_instructions is not None
    q = QuestionMultipleChoice(
        **valid_question | {"answering_instructions": "Please answer"}
    )
    assert q.answering_instructions == "Please answer"


def test_not_using_code():
    q = QuestionMultipleChoice(**(valid_question | {"use_code": False}))
    q._validate_answer({"answer": "OK"})


def test_QuestionMultipleChoice_extras():
    """Test QuestionFreeText extra functionalities."""
    q = QuestionMultipleChoice(**valid_question)
    # instructions
    # translate answer code to answer
    # assert q._translate_answer_code_to_answer(0, scenario=None) == "OK"
    # assert q._translate_answer_code_to_answer(1, scenario=None) == "Bad"
    # with pytest.raises(IndexError):
    #     q._translate_answer_code_to_answer(2, scenario=None)

    # _simulate_answer
    # assert q._simulate_answer().keys() == q._simulate_answer(human_readable=True).keys()
    # assert q._simulate_answer(human_readable=False)["answer"] in range(
    #     len(q.question_options)
    # )
    # simulated_answer = q._simulate_answer()
    # assert isinstance(simulated_answer, dict)
    # assert "answer" in simulated_answer
    # assert "comment" in simulated_answer
    # assert isinstance(simulated_answer["answer"], str)
    # assert len(simulated_answer["answer"]) <= Settings.MAX_ANSWER_LENGTH
    # assert len(simulated_answer["answer"]) > 0
    # assert simulated_answer["answer"] in q.question_options


@pytest.mark.parametrize("kwargs", [
    {"option_labels": {"OK": "Only one"}},
    {"option_labels": {"OK": "Fine", "Bad": 2}},
    {"option_labels": {"OK": "Fine", "Bad": "Fine"}, "use_code": True},
    {"option_labels": {"OK": "Fine", "Bad": "Fine"}, "option_sample_size": 1},
    {"option_labels": {"{{ x }}": "Fine", "Bad": "Fine"}, "question_options": ["{{ x }}", "Bad"]},
])
def test_labels_require_exact_fixed_string_keys(kwargs):
    from edsl.questions.exceptions import QuestionValueError

    with pytest.raises(QuestionValueError, match="option_labels"):
        QuestionMultipleChoice(**{**valid_question, **kwargs})


def test_model_selects_a_key_when_the_labels_match():
    from edsl import Model, Scenario, Survey

    q = QuestionMultipleChoice(**valid_question, option_labels={
        "OK": "{{ scenario.a | verbatim }}", "Bad": "{{ scenario.b | verbatim }}",
    })
    job = Survey([q]).by(Scenario(a="Same", b="Same")).by(Model("test", canned_response="Bad"))
    prompt = str(job.prompts().select("user_prompt").first())
    assert "OK: Same" in prompt and "Bad: Same" in prompt and "answer key" in prompt
    results = job.run(cache=False, disable_remote_inference=True, disable_remote_cache=True)
    assert results.select("answer.how_are_you").first() == "Bad"
    html = q.render({"scenario": {"a": "<b>", "b": "Same"}}).question_html_content
    assert 'value="OK"' in html and "&lt;b&gt;" in html
