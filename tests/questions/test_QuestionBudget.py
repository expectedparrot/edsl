import pytest
from edsl.questions.exceptions import (
    QuestionAnswerValidationError,
    QuestionValueError,
)
from edsl.questions import QuestionBudget
from edsl.questions.question_budget import QuestionBudget


# def test_QuestionBudget_main():
#    main()


valid_question = {
    "question_text": "How would you allocate $100?",
    "question_options": ["Pizza", "Ice Cream", "Burgers", "Salad"],
    "budget_sum": 100,
    "question_name": "food_budget",
}

valid_question_w_extras = {
    "question_text": "How would you allocate $100?",
    "question_options": ["Pizza", "Ice Cream", "Burgers", "Salad"],
    "budget_sum": 100,
    "question_name": "food_budget",
}


def test_QuestionBudget_construction():
    """Test QuestionBudget construction."""

    q = QuestionBudget(**valid_question)
    assert isinstance(q, QuestionBudget)
    assert q.question_text == valid_question["question_text"]
    assert q.question_options == valid_question["question_options"]

    q = QuestionBudget(**valid_question_w_extras)
    assert isinstance(q, QuestionBudget)
    assert q.question_name == valid_question_w_extras["question_name"]
    assert q.data == valid_question_w_extras

    # should raise an exception if question_text is missing
    invalid_question = valid_question.copy()
    invalid_question.pop("question_text")
    with pytest.raises(Exception):
        QuestionBudget(**invalid_question)
    # or if question_text is empty
    invalid_question = valid_question.copy()
    invalid_question.update({"question_text": ""})
    with pytest.raises(Exception):
        QuestionBudget(**invalid_question)
    # or if question_text is too long
    invalid_question = valid_question.copy()

    # invalid_question.update({"question_text": "a" * (Settings.MAX_QUESTION_LENGTH + 1)})
    # with pytest.raises(Exception):
    #     QuestionBudget(**invalid_question)

    # should raise an exception if question_options is missing
    invalid_question = valid_question.copy()
    invalid_question.pop("question_options")
    with pytest.raises(Exception):
        QuestionBudget(**invalid_question)
    # or if question_options is empty
    invalid_question = valid_question.copy()
    invalid_question.update({"question_options": []})
    with pytest.raises(Exception):
        QuestionBudget(**invalid_question)
    # a single option is valid
    single_option_question = valid_question.copy()
    single_option_question.update({"question_options": ["OK"]})
    assert QuestionBudget(**single_option_question).question_options == ["OK"]
    # or has duplicates
    invalid_question.update({"question_options": ["OK", "OK"]})
    with pytest.raises(Exception):
        QuestionBudget(**invalid_question)
    # or too many items
    # invalid_question.update(
    #     {
    #         "question_options": [
    #             str(uuid.uuid4()) for _ in range(Settings.MAX_NUM_OPTIONS + 1)
    #         ]
    #     }
    # )
    # with pytest.raises(Exception):
    #     QuestionBudget(**invalid_question)
    # # or not of type list of strings
    invalid_question.update({"question_options": [1, 2]})
    with pytest.raises(Exception):
        QuestionBudget(**invalid_question)
    invalid_question.update({"question_options": ["OK", 2]})
    with pytest.raises(Exception):
        QuestionBudget(**invalid_question)
    invalid_question.update({"question_options": ["OK", ""]})
    with pytest.raises(Exception):
        QuestionBudget(**invalid_question)
    invalid_question.update({"question_options": {"OK": "OK", "BAD": "BAD"}})
    with pytest.raises(Exception):
        QuestionBudget(**invalid_question)

    # should raise an exception if unexpected attribute is present
    invalid_question = valid_question.copy()
    invalid_question.update({"unexpected_attribute": "unexpected_attribute"})
    with pytest.raises(Exception):
        QuestionBudget(**invalid_question)


def test_QuestionBudget_answers():
    # valid_answer = {"answer": {"0": 25, "1": 25, "2": 25, "3": 25}, "comment": "Yum!"}
    valid_answer = {"answer": [25, 25, 25, 25], "comment": "Yum!"}
    q = QuestionBudget(**valid_question)
    # answer must be an integer or interpretable as integer
    q._validate_answer(valid_answer)
    # answer value required
    invalid_answer = valid_answer.copy()
    invalid_answer.update({"answer": None})
    with pytest.raises(QuestionAnswerValidationError):
        q._validate_answer({"answer": None})
    # all options must be present
    invalid_answer = valid_answer.copy()
    invalid_answer.update({"answer": {0: 50, 1: 25, 2: 25}})
    with pytest.raises(QuestionAnswerValidationError):
        q._validate_answer(invalid_answer)
    # answer must be in range of question_options
    invalid_answer = valid_answer.copy()
    invalid_answer.update({"answer": {0: 25, 1: 25, 2: 25, 3: 0, 4: 25}})
    with pytest.raises(QuestionAnswerValidationError):
        q._validate_answer(invalid_answer)
    # answers must sum to budget_sum
    invalid_answer = valid_answer.copy()
    invalid_answer.update({"answer": {0: 25, 1: 25, 2: 25, 3: 26}})
    with pytest.raises(QuestionAnswerValidationError):
        q._validate_answer(invalid_answer)
    # answers cannot be negative
    invalid_answer = valid_answer.copy()
    invalid_answer.update({"answer": {0: -1, 1: 25, 2: 25, 3: 51}})
    with pytest.raises(QuestionAnswerValidationError):
        q._validate_answer(invalid_answer)


def test_QuestionBudget_repairs_labeled_mapping_in_question_order():
    q = QuestionBudget(**valid_question)

    validated = q.response_validator.validate(
        {
            "answer": {
                "Salad": 10,
                "Pizza": 40,
                "Burgers": 20,
                "Ice Cream": 30,
            }
        }
    )

    assert validated["answer"] == [40, 30, 20, 10]


def test_QuestionBudget_repairs_small_rounding_residual():
    q = QuestionBudget(**valid_question)

    validated = q.response_validator.validate({"answer": [33.3, 33.3, 33.3, 0]})

    assert sum(validated["answer"]) == q.budget_sum
    assert validated["answer"] == pytest.approx([33.4, 33.3, 33.3, 0])
    assert validated["repair"]["rule"] == "correct_budget_rounding"


def test_QuestionBudget_assigns_underallocation_to_remainder_option():
    q = QuestionBudget(
        **valid_question,
        remainder_option="Salad",
    )

    raw = {"answer": [20, 20, 20, 5]}
    validated = q.response_validator.validate(raw)

    assert validated["answer"] == [20, 20, 20, 40]
    assert raw == {"answer": [20, 20, 20, 5]}
    assert validated["repair"] == {
        "rule": "assign_budget_residual",
        "original_total": 65.0,
        "residual": 35.0,
        "remainder_option": "Salad",
        "original_answer": [20.0, 20.0, 20.0, 5.0],
    }


def test_QuestionBudget_remainder_option_handles_small_overage_only():
    q = QuestionBudget(**valid_question, remainder_option="Salad")

    validated = q.response_validator.validate({"answer": [30, 30, 30, 10.09]})
    assert validated["answer"] == pytest.approx([30, 30, 30, 10])
    assert validated["repair"]["residual"] == pytest.approx(-0.09)

    with pytest.raises(QuestionAnswerValidationError):
        q.response_validator.validate({"answer": [30, 30, 30, 13]})


def test_QuestionBudget_remainder_option_leaves_exact_total_unchanged():
    q = QuestionBudget(**valid_question, remainder_option="Salad")

    validated = q.response_validator.validate({"answer": [25, 25, 25, 25]})

    assert validated["answer"] == [25, 25, 25, 25]
    assert validated.get("repair") is None


def test_QuestionBudget_remainder_option_round_trips_with_same_validation():
    from edsl.questions import QuestionBase

    local = QuestionBudget(**valid_question, remainder_option="Salad")
    remote = QuestionBase.from_dict(local.to_dict())
    raw = {"answer": [10, 10, 10, 0], "generated_tokens": "[10,10,10,0]"}

    assert remote.remainder_option == "Salad"
    assert remote.response_validator.validate(raw) == local.response_validator.validate(
        raw
    )


def test_QuestionBudget_rejects_unknown_remainder_option():
    with pytest.raises(QuestionValueError, match="remainder_option must be one of"):
        QuestionBudget(**valid_question, remainder_option="Other")


def test_QuestionBudget_defers_remainder_membership_for_dynamic_options():
    question = QuestionBudget(
        question_name="budget",
        question_text="Allocate your budget",
        question_options="{{ scenario.options }}",
        budget_sum=100,
        remainder_option="Other",
    )

    assert question.remainder_option == "Other"


def test_QuestionBudget_repairs_single_labeled_allocation_string():
    q = QuestionBudget(
        question_name="revenue_split",
        question_text="Allocate revenue.",
        question_options=["Product revenue %", "Advertising revenue %"],
        budget_sum=100,
    )

    validated = q.response_validator.validate(
        {"answer": ["Product revenue %: 50, Advertising revenue %: 50"]}
    )

    assert validated["answer"] == [50, 50]


def test_QuestionBudget_rejects_partial_labeled_allocation_string():
    q = QuestionBudget(
        question_name="revenue_split",
        question_text="Allocate revenue.",
        question_options=["Product revenue %", "Advertising revenue %"],
        budget_sum=100,
    )

    with pytest.raises(QuestionAnswerValidationError):
        q.response_validator.validate({"answer": ["Product revenue %: 100"]})


@pytest.mark.parametrize(
    "answer",
    [
        [30, 30, 30, 0],  # discrepancy is too large to be rounding
        [40, 30, -1, 31],  # repair must not mask a negative allocation
        {"Pizza": 50, "unknown": 50},  # labels do not identify every option
    ],
)
def test_QuestionBudget_does_not_repair_unsafe_answers(answer):
    q = QuestionBudget(**valid_question)

    with pytest.raises(QuestionAnswerValidationError):
        q.response_validator.validate({"answer": answer})


def test_QuestionBudget_regex_repair_preserves_negative_sign():
    q = QuestionBudget(**valid_question)

    with pytest.raises(QuestionAnswerValidationError):
        q.response_validator.validate({"answer": "40, 30, -1, 31"})


def test_QuestionBudget_extras():
    """Test QuestionBudget's extra functionalities."""
    q = QuestionBudget(**valid_question)
    # instructions
    # translate
    assert q._translate_answer_code_to_answer([25, 25, 25, 25], {}) == [
        {"Pizza": 25},
        {"Ice Cream": 25},
        {"Burgers": 25},
        {"Salad": 25},
    ]
    # _simulate_answer
    # assert q._simulate_answer().keys() == q._simulate_answer(human_readable=True).keys()
    # simulated_answer = q._simulate_answer(human_readable=False)
    # assert isinstance(simulated_answer, dict)
    # assert "answer" in simulated_answer
    # assert "comment" in simulated_answer
    # assert isinstance(simulated_answer["answer"], dict)
    # assert all(
    #     [type(k) == int and k in range(len(q.question_options))]
    #     for k in simulated_answer["answer"].keys()
    # )
    # assert round(sum(simulated_answer["answer"].values())) == q.budget_sum
    # assert list(q._simulate_answer(human_readable=False)["answer"].keys()) == list(
    #     range(len(q.question_options))
    # )
    # # form elements


@pytest.mark.parametrize("labels", [
    {"a": "A"}, {"a": "A", "b": 1}, {"a": "A", "b": "B", "c": "C"}, ["a", "b"],
])
def test_budget_labels_require_complete_keyed_text(labels):
    with pytest.raises(QuestionValueError, match="option_labels"):
        QuestionBudget("budget", "Split", ["a", "b"], 100, option_labels=labels)


def test_budget_labels_are_optional_and_literal_in_html():
    assert "option_labels" not in QuestionBudget(**valid_question).to_dict()
    budget = QuestionBudget("budget", "Split", ["a", "b"], 100,
                            option_labels={"a": "<b>X</b>", "b": "<b>X</b>"})
    html = budget.question_html_content
    assert html.count("&lt;b&gt;X&lt;/b&gt;") == 2
    assert 'name="budget[a]"' in html and 'name="budget[b]"' in html


def test_budget_limits_constrain_individual_allocations_after_roundtrip():
    params = dict(question_text="Allocate", question_name="shares",
                  question_options=["A", "B", "C"], budget_sum=100)
    q = QuestionBudget(**params, min_value=1, max_value=75)
    q = QuestionBudget.from_dict(q.to_dict())
    prompt = q.get_instructions().render(q.data).text
    assert "at least 1" in prompt and "at most 75" in prompt
    assert 'min="1" max="75"' in q.question_html_content
    model = q.create_response_model()
    for a in ([1, 24, 75], [1, 24.5, 74.5]):
        assert model(answer=a).answer == a
    for a in ([0, 25, 75], [1, 23, 76], [0.5, 25, 74.5]):
        with pytest.raises(ValueError):
            model(answer=a)
    for _ in range(50):
        assert sum(model(**q._simulate_answer()).answer) == 100
    for low, high in [(0, 33), (34, 100), (10, 9), (True, 50), (1.1, 90), (-1, 100)]:
        with pytest.raises(QuestionValueError):
            QuestionBudget(**params, min_value=low, max_value=high)
    flexible = QuestionBudget(**params, max_value=10, permissive=True)
    assert flexible._simulate_answer()["answer"] == [10, 10, 10]
    assert "min_value" not in QuestionBudget(**params).to_dict()
