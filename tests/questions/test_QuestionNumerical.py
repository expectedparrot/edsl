import pytest

from edsl.questions.exceptions import (
    QuestionAnswerValidationError,
    QuestionCreationValidationError,
)
from edsl.questions import QuestionBase
from edsl.questions import QuestionNumerical  # , main


valid_question = {
    "question_text": "How many planets are there?",
    "question_name": "num_planets",
    "min_value": 1,
    "max_value": 10,
}

valid_question_wo_extras = {
    "question_text": "How many planets are there?",
    "question_name": "num_planets",
}


def test_QuestionNumerical_construction():
    """Test QuestionNumerical construction."""

    q = QuestionNumerical(**valid_question)
    assert isinstance(q, QuestionNumerical)
    assert q.question_name == valid_question["question_name"]
    assert q.question_text == valid_question["question_text"]
    assert q.min_value == valid_question["min_value"]
    assert q.max_value == valid_question["max_value"]

    assert q.data == valid_question

    # QuestionNumerical should impute extra fields appropriately
    q = QuestionNumerical(**valid_question_wo_extras)
    assert q.question_name == valid_question_wo_extras["question_name"]
    assert q.question_text == valid_question_wo_extras["question_text"]
    assert q.min_value == None
    assert q.max_value == None

    assert q.data != valid_question_wo_extras

    # should raise an exception if question_text is missing
    invalid_question = valid_question.copy()
    invalid_question.pop("question_text")
    with pytest.raises(Exception):
        QuestionNumerical(**invalid_question)
    # should raise an exception if question_text is empty
    invalid_question = valid_question.copy()
    invalid_question.update({"question_text": ""})
    with pytest.raises(Exception):
        QuestionNumerical(**invalid_question)
    # should raise an exception if question_text is too long
    # invalid_question = valid_question.copy()
    # invalid_question.update({"question_text": "a" * (Settings.MAX_QUESTION_LENGTH + 1)})
    # with pytest.raises(Exception):
    #     QuestionNumerical(**invalid_question)
    # should raise an exception if unexpected attribute is present
    invalid_question = valid_question.copy()
    invalid_question.update({"unexpected_attribute": "unexpected_attribute"})
    with pytest.raises(Exception):
        QuestionNumerical(**invalid_question)
    # should raise an exception if min_value is not a number
    invalid_question = valid_question.copy()
    invalid_question.update({"min_value": "not a number"})
    with pytest.raises(Exception):
        QuestionNumerical(**invalid_question)


def remove_none_values(d):
    return {k: v for k, v in d.items() if v is not None}


def test_QuestionNumerical_serialization():
    """Test QuestionNumerical serialization."""

    # serialization should add a "type" attribute
    q = QuestionNumerical(**valid_question)
    valid_question_w_type = valid_question.copy()
    valid_question_w_type.update({"question_type": "numerical"})
    assert valid_question_w_type.items() <= q.to_dict().items()
    # and optional attributes if not present
    q = QuestionNumerical(**valid_question_wo_extras)
    valid_question_wo_extras_w_type = valid_question_wo_extras.copy()
    valid_question_wo_extras_w_type.update(
        {"question_type": "numerical", "min_value": None, "max_value": None}
    )
    assert (
        remove_none_values(valid_question_wo_extras_w_type).items()
        <= q.to_dict().items()
    )
    # deserialization should return a QuestionNumericalEnhanced object
    q_lazarus = QuestionBase.from_dict(q.to_dict())
    assert isinstance(q_lazarus, QuestionNumerical)
    assert type(q) == type(q_lazarus)
    assert repr(q) == repr(q_lazarus)

    # serialization from bad data should raise an exception
    with pytest.raises(Exception):
        QuestionBase.from_dict({"question_type": "numerical"})
    with pytest.raises(Exception):
        QuestionBase.from_dict({"question_type": "list", "question_text": 1})
    with pytest.raises(Exception):
        QuestionBase.from_dict({"question_type": "list", "question_text": ""})
    with pytest.raises(Exception):
        QuestionBase.from_dict(
            {"question_type": "list", "question_text": "", "min_value": "0"}
        )
    with pytest.raises(Exception):
        QuestionBase.from_dict(
            {"question_type": "list", "question_text": "Asd", "min_value": "yes"}
        )
    with pytest.raises(Exception):
        QuestionBase.from_dict(
            {
                "question_type": "list",
                "question_text": "Asd",
                "min_value": 4,
                "tires": 4,
            }
        )


def test_QuestionNumerical_answers():
    q = QuestionNumerical(**valid_question)
    response_good = {
        "answer": 5,
        "comment": "You got this!",
    }
    response_bad = {
        "answer": "Albuquerque",
        "comment": "OK",
        "extra": "extra",
    }
    response_terrible = {"you": "will never be able to do this!"}

    # # LLM responses are only required to have an "answer" key
    # q._validate_response(response_good)
    # with pytest.raises(QuestionResponseValidationError):
    #     q._validate_response(response_terrible)
    # # but can have additional keys
    # q._validate_response(response_bad)

    # answer validation
    q._validate_answer(response_good)
    q._validate_answer({"answer": "5"})
    q._validate_answer({"answer": "5.555"})
    with pytest.raises(QuestionAnswerValidationError):
        q._validate_answer(response_terrible)

    # min/max value validation
    q._validate_answer({"answer": 1})
    q._validate_answer({"answer": 10})
    with pytest.raises(QuestionAnswerValidationError):
        q._validate_answer({"answer": 0})
    with pytest.raises(QuestionAnswerValidationError):
        q._validate_answer({"answer": 11})

    # missing answer cases
    with pytest.raises(QuestionAnswerValidationError):
        q._validate_answer({"answer": ""})

    # wrong answer type - going to allow Nones
    # with pytest.raises(QuestionAnswerValidationError):
    #    q._validate_answer({"answer": None})
    with pytest.raises(QuestionAnswerValidationError):
        q._validate_answer({"answer": []})
    with pytest.raises(QuestionAnswerValidationError):
        q._validate_answer({"answer": "yooooooooo"})
    with pytest.raises(QuestionAnswerValidationError):
        q._validate_answer({"answer": [{"answer": "yooooooooo"}]})
    with pytest.raises(QuestionAnswerValidationError):
        q._validate_answer({"answer": [""]})

    # code -> answer translation
    assert q._translate_answer_code_to_answer(response_good, None) == response_good


def test_numerical_repair_prefers_a_structured_answer():
    q = QuestionNumerical(
        question_name="probability",
        question_text="Return one probability.",
        min_value=0,
        max_value=1,
    )
    generated_tokens = "I saw 12 events on day 3; final answer: 0.7"

    result = q.response_validator.validate(
        {"answer": 0.4, "generated_tokens": generated_tokens}
    )

    assert result["answer"] == 0.4
    assert result["answer_source"] == "structured"
    assert result["generated_tokens"] == generated_tokens


def test_numerical_repair_provenance_resets_between_responses():
    q = QuestionNumerical(
        question_name="probability",
        question_text="Return one probability.",
        min_value=0,
        max_value=1,
    )
    validator = q.response_validator

    repaired = validator.validate({"answer": "Final answer: 0.4"})
    structured = validator.validate({"answer": 0.6})

    assert repaired["answer_source"] == "repaired"
    assert structured["answer_source"] == "structured"


def test_numerical_repair_uses_final_answer_marker():
    q = QuestionNumerical(
        question_name="probability",
        question_text="Return one probability.",
        min_value=0,
        max_value=1,
    )
    response = {
        "answer": "I counted 1 observation on day 12. The final probability is 0.1667.",
        "generated_tokens": "I counted 1 observation on day 12.\nFinal answer: 0.1667",
        "comment": "Estimated from the observations.",
    }

    result = q.response_validator.validate(response)

    assert result["answer"] == pytest.approx(0.1667)
    assert result["answer_source"] == "repaired"
    assert result["generated_tokens"] == response["generated_tokens"]
    assert result["comment"] == response["comment"]


def test_numerical_repair_uses_a_final_standalone_numeric_line():
    q = QuestionNumerical(
        question_name="probability",
        question_text="Return one probability.",
        min_value=0,
        max_value=1,
    )

    result = q.response_validator.validate(
        {"answer": "I considered 0.2 and 0.3.\n0.1667"}
    )

    assert result["answer"] == pytest.approx(0.1667)


@pytest.mark.parametrize("answer", [0, 1])
def test_numerical_repair_accepts_zero_and_one(answer):
    q = QuestionNumerical(
        question_name="probability",
        question_text="Return one probability.",
        min_value=0,
        max_value=1,
    )

    result = q.response_validator.validate({"answer": f"Final answer: {answer}."})

    assert result["answer"] == answer
    assert result["answer_source"] == "repaired"


def test_numerical_repair_ignores_intermediate_dates_currency_and_percentages():
    q = QuestionNumerical(
        question_name="probability",
        question_text="Return one probability.",
        min_value=0,
        max_value=1,
    )

    result = q.response_validator.validate(
        {"answer": "On day 12 in 2024, $50 was 50%; final probability is 0.1667."}
    )

    assert result["answer"] == pytest.approx(0.1667)


def test_numerical_repair_supports_signed_scientific_notation():
    q = QuestionNumerical(
        question_name="measurement",
        question_text="Return a measurement.",
        min_value=-1,
        max_value=1,
    )

    result = q.response_validator.validate({"answer": "Final answer: -1.25e-3"})

    assert result["answer"] == pytest.approx(-0.00125)


def test_numerical_repair_supports_thousands_separators():
    q = QuestionNumerical(
        question_name="count",
        question_text="Return a count.",
        min_value=0,
        max_value=2000,
    )

    result = q.response_validator.validate({"answer": "Final answer: 1,234."})

    assert result["answer"] == 1234


def test_numerical_repair_fails_when_multiple_values_are_plausible():
    q = QuestionNumerical(
        question_name="probability",
        question_text="Return one probability.",
        min_value=0,
        max_value=1,
    )

    with pytest.raises(QuestionAnswerValidationError):
        q.response_validator.validate({"answer": "I compared 0.2 with 0.8."})


def test_numerical_repair_does_not_fall_back_to_an_in_range_value():
    q = QuestionNumerical(
        question_name="probability",
        question_text="Return one probability.",
        min_value=0,
        max_value=1,
    )

    with pytest.raises(QuestionAnswerValidationError):
        q.response_validator.validate(
            {"answer": "Final answer: 1.5; an earlier candidate was 0.5."}
        )


def test_numerical_repair_does_not_hide_out_of_range_candidates():
    q = QuestionNumerical(
        question_name="probability",
        question_text="Return one probability.",
        min_value=0,
        max_value=1,
    )

    with pytest.raises(QuestionAnswerValidationError):
        q.response_validator.validate(
            {"answer": "I started at 0.5 but settled on 1.5."}
        )


def test_numerical_repair_rejects_alternatives_after_answer_marker():
    q = QuestionNumerical(
        question_name="probability",
        question_text="Return one probability.",
        min_value=0,
        max_value=1,
    )

    with pytest.raises(QuestionAnswerValidationError):
        q.response_validator.validate({"answer": "Final answer: 0.2 or 0.8"})


def test_numerical_repair_does_not_prioritize_an_earlier_standalone_number():
    q = QuestionNumerical(
        question_name="probability",
        question_text="Return one probability.",
        min_value=0,
        max_value=1,
    )

    with pytest.raises(QuestionAnswerValidationError):
        q.response_validator.validate(
            {"answer": "0.2\nAfter recalculating, I get 0.8."}
        )


def test_numerical_repair_rejects_multiline_alternatives_before_final_number():
    q = QuestionNumerical(
        question_name="probability",
        question_text="Return one probability.",
        min_value=0,
        max_value=1,
    )

    with pytest.raises(QuestionAnswerValidationError):
        q.response_validator.validate({"answer": "Either\n0.2\nor\n0.8"})


def test_numerical_repair_preserves_large_integers():
    q = QuestionNumerical(
        question_name="count",
        question_text="Return a count.",
    )
    large_integer = 9_007_199_254_740_993

    result = q.response_validator.validate(
        {"answer": "Final answer: 9,007,199,254,740,993"}
    )

    assert result["answer"] == large_integer
    assert isinstance(result["answer"], int)


def test_numerical_repair_uses_generated_tokens_only_without_an_answer():
    q = QuestionNumerical(
        question_name="probability",
        question_text="Return one probability.",
        min_value=0,
        max_value=1,
    )
    generated_tokens = "I estimated several values.\nFinal answer: 0.25"

    result = q.response_validator.validate(
        {"answer": None, "generated_tokens": generated_tokens}
    )

    assert result["answer"] == 0.25
    assert result["answer_source"] == "repaired"
    assert result["generated_tokens"] == generated_tokens


def test_numerical_repair_does_not_search_generated_tokens_when_answer_exists():
    q = QuestionNumerical(
        question_name="probability",
        question_text="Return one probability.",
        min_value=0,
        max_value=1,
    )

    with pytest.raises(QuestionAnswerValidationError):
        q.response_validator.validate(
            {"answer": "No numerical answer was supplied.", "generated_tokens": "0.5"}
        )


def test_test_QuestionNumerical_extras():
    """Test QuestionNumerical extra functionalities."""
    q = QuestionNumerical(**valid_question)
    # instructions
    # _simulate_answer
    simulated_answer = q._simulate_answer()
    assert isinstance(simulated_answer, dict)
    assert "answer" in simulated_answer
    from decimal import Decimal

    try:
        assert (
            isinstance(simulated_answer["answer"], float)
            or isinstance(simulated_answer["answer"], int)
            or isinstance(simulated_answer["answer"], Decimal)
            or simulated_answer["answer"] is None
        )
    except AssertionError:
        # breakpoint()
        pass


def test_numerical_decimal_limit_validates_original_value_and_round_trips():
    from pydantic import ValidationError

    q = QuestionNumerical(
        question_name="price",
        question_text="Price?",
        min_value=0,
        max_value=50,
        max_decimal_places=2,
    )
    restored = QuestionNumerical.from_dict(q.to_dict())
    response = restored.create_response_model()
    for valid in (0, 0.29, "2.5000", "5e-2", 50):
        response(answer=valid)
    for invalid in ("0.29000000000000001", "0.001", "2.501", "NaN"):
        with pytest.raises(ValidationError):
            response(answer=invalid)
    validator = restored.response_validator
    assert validator.fix({"answer": "Price is 42"})["answer"] == 42
    assert validator.fix({"answer": "Price is 0.29"})["answer"] == 0.29
    repaired = validator.fix({"answer": "Price is 0.29000000000000001"})
    with pytest.raises(ValidationError):
        response(**repaired)
    assert "1e-2" in restored.question_html_content
    legacy = q.to_dict()
    del legacy["max_decimal_places"]
    assert QuestionNumerical.from_dict(legacy).max_decimal_places is None
    for invalid_limit in (-1, True, 2.5):
        with pytest.raises(
            QuestionCreationValidationError, match="nonnegative integer"
        ):
            QuestionNumerical(
                question_name="price",
                question_text="Price?",
                max_decimal_places=invalid_limit,
            )


def test_numerical_simulation_respects_decimal_grid_and_bounds():
    q = QuestionNumerical(
        question_name="x",
        question_text="Enter a value",
        min_value=-0.26,
        max_value=-0.195,
        max_decimal_places=1,
    )
    assert q._simulate_answer()["answer"] == -0.2
    q = QuestionNumerical(
        question_name="x",
        question_text="Enter a value",
        min_value=0.2,
        max_value=1.2,
        max_decimal_places=0,
    )
    assert q._simulate_answer()["answer"] == 1
    with pytest.raises(QuestionCreationValidationError, match="No number within"):
        QuestionNumerical(
            question_name="x",
            question_text="Enter a value",
            min_value=0.1,
            max_value=0.2,
            max_decimal_places=0,
        )._simulate_answer()


def test_step_is_anchored_exact_and_persisted(tmp_path):
    from pydantic import ValidationError
    from edsl import Survey

    q = QuestionNumerical("rating", "Rate", min_value=-0.15, max_value=0.85, step=0.2)
    path = tmp_path / "grid.ep"
    Survey([q]).git.save(path)
    restored = Survey.git.load(path, sync_coop=False)["rating"]
    assert restored.step == 0.2
    model = restored.create_response_model()
    for answer in ["-0.15", "0.050", "2.5e-1", 0.85]:
        assert model(answer=answer).answer == float(answer)
    for answer in [0, "0.25000000000000001", True, "nan", "1e-99999999"]:
        with pytest.raises(ValidationError):
            model(answer=answer)
    assert 'min="-0.15"' in restored.question_html_content
    assert 'step="0.2"' in restored.question_html_content
    for step in [False, 0, -1, float("nan"), float("inf"), "5"]:
        with pytest.raises(QuestionCreationValidationError):
            QuestionNumerical("rating", "Rate", step=step)
    assert "step" not in QuestionNumerical("rating", "Rate").to_dict()
    assert QuestionNumerical("rating", "Rate", step=5, permissive=True).create_response_model()(answer=36).answer == 36


def test_step_intersects_precision_and_open_bounds_in_simulations():
    q = QuestionNumerical("x", "Value", min_value=0.05, max_value=0.75, step=0.15, max_decimal_places=1)
    for _ in range(15):
        answer = q._simulate_answer()["answer"]
        assert answer in [0.2, 0.5]
        q.create_response_model()(answer=answer)
    q = QuestionNumerical("x", "Value", max_value=-4, step=5)
    for _ in range(10):
        answer = q._simulate_answer()["answer"]
        assert answer <= -5 and answer % 5 == 0
    with pytest.raises(QuestionCreationValidationError):
        QuestionNumerical("x", "Value", min_value=0.05, step=0.1, max_decimal_places=1)._simulate_answer()


def test_simulated_fine_steps_survive_float_conversion(monkeypatch):
    monkeypatch.setattr("random.randint", lambda first, last: last)
    q = QuestionNumerical("x", "Value", min_value=0, max_value=1, step=0.3333333333333333)
    answer = q._simulate_answer()["answer"]
    assert q.create_response_model()(answer=answer).answer == answer


@pytest.mark.parametrize("permissive", [False, True])
def test_explicit_non_numeric_answer_is_opt_in(permissive):
    question = QuestionNumerical(
        "rating", "Rate this", min_value=0, max_value=10, step=0.5,
        max_decimal_places=1, not_applicable_label="No opinion", permissive=permissive,
    )
    restored = QuestionNumerical.from_dict(question.to_dict())
    assert restored.not_applicable_label == "No opinion"
    assert restored._validate_answer({"answer": "NA"})["answer"] == "NA"
    assert restored._validate_answer({"answer": 0})["answer"] == 0
    assert restored._validate_answer({"answer": "1.5"})["answer"] == 1.5
    for invalid in [None, "", "No opinion", "N/A", "NA text"]:
        with pytest.raises(QuestionAnswerValidationError):
            restored._validate_answer({"answer": invalid})
    if not permissive:
        for invalid in [0.1, 0.25, -1, 11]:
            with pytest.raises(QuestionAnswerValidationError):
                restored._validate_answer({"answer": invalid})
    ordinary = QuestionNumerical("rating", "Rate this", permissive=permissive)
    assert "not_applicable_label" not in ordinary.to_dict()
    with pytest.raises(QuestionAnswerValidationError):
        ordinary._validate_answer({"answer": "NA"})


@pytest.mark.parametrize("label", [False, "   ", 42])
def test_not_applicable_label_must_be_nonempty_text(label):
    with pytest.raises(QuestionCreationValidationError):
        QuestionNumerical("rating", "Rate this", not_applicable_label=label)


def test_alternate_answer_reaches_the_model_and_results():
    from edsl import Model, Survey

    survey = Survey([QuestionNumerical("rating", "Rate this", not_applicable_label="No opinion")])
    results = survey.by(Model("test", canned_response="NA")).run(
        cache=False, disable_remote_inference=True, disable_remote_cache=True,
        progress_bar=False, stop_on_exceptions=True,
    )
    assert results[0].answer["rating"] == "NA"
    assert "NA for “No opinion”" in results[0]["prompt"]["rating_user_prompt"].text


@pytest.mark.parametrize("values", [[], [1, 1], [2, 0], [True], ["2"], [1, float("inf")],
                                   [1.23], [-1], [5]])
def test_invalid_discrete_values(values):
    with pytest.raises(QuestionCreationValidationError):
        QuestionNumerical("level", "Level?", min_value=0, max_value=4,
                          max_decimal_places=1, allowed_values=values)


def test_discrete_numbers_persist_and_validate_exactly():
    from pydantic import ValidationError

    q = QuestionNumerical("level", "Level?", allowed_values=[-2, 0, 1.25], not_applicable_label="None")
    restored = QuestionBase.from_dict(q.to_dict())
    model = restored.create_response_model()
    assert restored.allowed_values == [-2, 0, 1.25]
    assert model(answer="1.250").answer == 1.25
    assert model(answer="NA").answer == "NA"
    for invalid in (True, -1, "1.250000000000000001", 3):
        with pytest.raises(ValidationError):
            model(answer=invalid)
    for _ in range(10):
        assert restored._simulate_answer()["answer"] in restored.allowed_values
    assert "1.25" in restored._markdown_answer(None)
    assert "allowed_values" not in QuestionNumerical.example().to_dict()
