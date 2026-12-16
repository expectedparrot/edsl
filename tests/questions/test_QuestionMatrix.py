import pytest
from edsl.questions.exceptions import QuestionAnswerValidationError
from edsl.questions import QuestionBase
from edsl.questions.question_matrix import QuestionMatrix
from edsl.questions.exceptions import QuestionCreationValidationError

valid_question = {
    "question_name": "child_happiness",
    "question_text": "How happy would you be with different numbers of children?",
    "question_items": ["No children", "1 child", "2 children", "3 or more children"],
    "question_options": [1, 2, 3, 4, 5],
    "option_labels": {1: "Very sad", 3: "Neutral", 5: "Extremely happy"},
}


def test_QuestionMatrix_construction():
    """Test QuestionMatrix construction."""
    # Basic construction
    q = QuestionMatrix(**valid_question)
    assert isinstance(q, QuestionMatrix)
    assert q.question_name == valid_question["question_name"]
    assert q.question_text == valid_question["question_text"]
    assert q.question_items == valid_question["question_items"]
    assert q.question_options == valid_question["question_options"]
    assert q.option_labels == valid_question["option_labels"]


def test_matrix_row_randomization_configuration_roundtrip():
    q = QuestionMatrix(
        **valid_question,
        randomize_items=True,
        items_to_pin=["3 or more children"],
    )

    restored = QuestionMatrix.from_dict(q.to_dict())

    assert restored.randomize_items is True
    assert restored.items_to_pin == ["3 or more children"]


def test_default_matrix_serialization_is_unchanged():
    q = QuestionMatrix(**valid_question)

    assert "allow_partial" not in q.to_dict()
    assert "randomize_items" not in q.to_dict()
    assert "items_to_pin" not in q.to_dict()

    # Construction without labels
    q = QuestionMatrix(
        **{k: v for k, v in valid_question.items() if k != "option_labels"}
    )
    assert q.option_labels == {}

    # Invalid constructions
    with pytest.raises(
        QuestionCreationValidationError,
        match="`question_name` is not a valid variable name",
    ):
        QuestionMatrix(
            question_name="",
            **{k: v for k, v in valid_question.items() if k != "question_name"},
        )

    with pytest.raises(
        QuestionCreationValidationError,
        match="question_text cannot be empty or too short!",
    ):
        QuestionMatrix(
            question_text="",
            **{k: v for k, v in valid_question.items() if k != "question_text"},
        )

    with pytest.raises(
        QuestionCreationValidationError, match="Too few question options"
    ):
        QuestionMatrix(
            question_items=[],
            **{k: v for k, v in valid_question.items() if k != "question_items"},
        )

    q.question_items = ["No children"]
    assert q.question_items == ["No children"]

    with pytest.raises(
        QuestionCreationValidationError, match="Too few question options"
    ):
        QuestionMatrix(
            question_options=[],
            **{k: v for k, v in valid_question.items() if k != "question_options"},
        )


def test_QuestionMatrix_validation():
    """Test answer validation."""
    q = QuestionMatrix(**valid_question)

    # Valid answer
    valid_answer = {
        "answer": {
            "No children": 1,
            "1 child": 2,
            "2 children": 3,
            "3 or more children": 4,
        }
    }
    q._validate_answer(valid_answer)

    # Missing items
    with pytest.raises(QuestionAnswerValidationError):
        q._validate_answer({"answer": {"No children": 1, "1 child": 2}})

    # Invalid options
    with pytest.raises(QuestionAnswerValidationError):
        q._validate_answer(
            {
                "answer": {
                    "No children": 1,
                    "1 child": 2,
                    "2 children": 6,
                    "3 or more children": 4,
                }
            }
        )


def test_QuestionMatrix_serialization():
    """Test serialization."""
    q = QuestionMatrix(**valid_question)
    serialized = q.to_dict()

    assert serialized["question_type"] == "matrix"
    assert serialized["question_name"] == valid_question["question_name"]
    assert serialized["question_items"] == valid_question["question_items"]
    assert serialized["question_options"] == valid_question["question_options"]

    deserialized = QuestionBase.from_dict(serialized)
    assert isinstance(deserialized, QuestionMatrix)
    assert deserialized.question_name == q.question_name
    assert deserialized.question_items == q.question_items
    assert deserialized.question_options == q.question_options


def test_QuestionMatrix_html():
    """Test HTML generation."""
    q = QuestionMatrix(**valid_question)
    html = q.question_html_content

    assert "table" in html
    assert "matrix-question" in html
    assert all(item in html for item in q.question_items)
    assert all(str(option) in html for option in q.question_options)
    assert all(label in html for label in q.option_labels.values())


def test_QuestionMatrix_example():
    """Test example creation."""
    q = QuestionMatrix.example()
    assert isinstance(q, QuestionMatrix)
    assert q.question_name == "child_happiness"
    assert len(q.question_items) > 0
    assert len(q.question_options) > 0
    assert len(q.option_labels) > 0


def test_QuestionMatrix_simulation():
    """Test answer simulation."""
    q = QuestionMatrix(**valid_question)
    simulated = q._simulate_answer()

    assert isinstance(simulated, dict)
    assert "answer" in simulated
    assert isinstance(simulated["answer"], dict)
    assert set(simulated["answer"].keys()) == set(q.question_items)
    assert all(answer in q.question_options for answer in simulated["answer"].values())


def test_QuestionMatrix_numeric_key_fix():
    """Test the fix for responses with numeric keys like {"0": 1, "1": 3, "2": 0}."""
    # Use permissive mode to avoid validation failures
    q = QuestionMatrix(
        question_name="test_numeric_keys",
        question_text="How often do you use each of the following?",
        question_items=["Use TikTok", "Use Instagram", "Use BlueSky"],
        question_options=[
            "Never",
            "Rarely",
            "Now and then",
            "Quite regularly",
            "Very regularly",
        ],
        permissive=True,
    )

    # This is the format that caused the validation error in production
    numeric_response = {
        "answer": {"0": 1, "1": 3, "2": 0},
        "comment": "I rarely use TikTok, quite regularly use Instagram, and never use BlueSky.",
        "generated_tokens": '{"0": 1, "1": 3, "2": 0}\n\nI rarely use TikTok, quite regularly use Instagram, and never use BlueSky.',
    }

    # First test the direct fix method to see if it correctly converts the response
    fixed_response = q.response_validator.fix(numeric_response, verbose=True)

    # Assert each item is in the fixed response
    assert "Use TikTok" in fixed_response["answer"]
    assert "Use Instagram" in fixed_response["answer"]
    assert "Use BlueSky" in fixed_response["answer"]

    # Check that all items are present
    assert len(fixed_response["answer"]) == len(q.question_items)

    # Now create a production-like test with string options
    q2 = QuestionMatrix(
        question_name="test_numeric_keys_string_options",
        question_text="How often do you use each of the following?",
        question_items=["Use TikTok", "Use Instagram", "Use BlueSky"],
        question_options=[
            "Never",
            "Rarely",
            "Now and then",
            "Quite regularly",
            "Very regularly",
        ],
    )

    # Set up generated tokens with the JSON format that's causing the issue
    response_with_json = {
        "answer": {"0": 1, "1": 3, "2": 0},
        "comment": "I rarely use TikTok, quite regularly use Instagram, and never use BlueSky.",
        "generated_tokens": '{"0": 1, "1": 3, "2": 0}',
    }

    # This should now work because our fix properly maps numeric keys to item names and values to option strings
    try:
        fixed_data = q2.response_validator.fix(response_with_json, verbose=True)
        # If any item is missing from the fixed data, the test will fail
        assert "Use TikTok" in fixed_data["answer"]
        assert "Use Instagram" in fixed_data["answer"]
        assert "Use BlueSky" in fixed_data["answer"]
    except Exception as e:
        assert False, f"Failed to fix a response with numeric keys: {e}"


@pytest.mark.parametrize(
    "answer", [{}, {"X": "Low"}, {"Y": "High"}, {"X": "High", "Y": "Low"}]
)
def test_optional_matrix_keeps_only_submitted_rows(answer):
    q = QuestionMatrix(
        "m", "Rate each row.", ["X", "Y"], ["Low", "High"], allow_partial=True
    )
    assert q._validate_answer({"answer": answer})["answer"] == answer


@pytest.mark.parametrize(
    "answer",
    [
        {"2": 0},
        {"0": 2},
        {"0": 1, "2": 1},
        {"X": "Low", "Y": "invalid"},
        {"X": "Low", "unknown": "High"},
        {"0": False},
        None,
    ],
)
def test_optional_matrix_rejects_invalid_entries(answer):
    q = QuestionMatrix(
        "m", "Rate each row.", ["X", "Y"], ["Low", "High"], allow_partial=True
    )
    with pytest.raises(QuestionAnswerValidationError):
        q._validate_answer({"answer": answer})


@pytest.mark.parametrize("reply,expected", [('{"1":0}', {"Y": "Low"}), ("{}", {})])
def test_optional_matrix_interview_and_package(tmp_path, reply, expected):
    from edsl import Model, Results, Survey

    q = QuestionMatrix(
        "m", "Rate each row.", ["X", "Y"], ["Low", "High"], allow_partial=True
    )
    survey_path = str(tmp_path / "matrix.ep")
    Survey([q]).save(survey_path)
    survey = Survey.load(survey_path)
    assert survey.questions[0].allow_partial
    results = survey.by(Model("test", canned_response={"m": reply})).run(
        disable_remote_cache=True,
        disable_remote_inference=True,
        cache=False,
        progress_bar=False,
    )
    assert "Omit unanswered rows" in results[0]["prompt"]["m_user_prompt"].text
    path = str(tmp_path / "answers.ep")
    results.save(path)
    assert Results.load(path)[0].answer["m"] == expected


def test_optional_matrix_numeric_labels_are_distinct_from_displayed_codes():
    q = QuestionMatrix("m", "Rate each row.", ["1", "0"], [1, 0], allow_partial=True)
    # Stored labels and a model answering the coded prompt describe different cells.
    assert q._validate_answer({"answer": {"1": 0}})["answer"] == {"1": 0}
    assert q._validate_answer({"answer": {"1": 0}, "generated_tokens": '{"1":0}'})[
        "answer"
    ] == {"0": 1}


def test_optional_matrix_human_results_preserve_answer_and_presentation(tmp_path):
    import json
    from edsl import Results, Survey

    survey = Survey(
        [
            QuestionMatrix(
                "m",
                "Rate each row.",
                ["X", "Y"],
                ["Low", "High"],
                allow_partial=True,
            )
        ]
    )
    submissions = [({"Y": "Low"}, True), ({}, True), (None, True), (None, False)]
    rows = [
        {
            "response_uuid": f"respondent-{i}",
            "response_json_string": json.dumps(
                {"m": {"answer": answer, "question_presented": presented}}
            ),
        }
        for i, (answer, presented) in enumerate(submissions)
    ]
    path = str(tmp_path / "human.ep")
    Results.from_human_responses(survey, rows).save(path)
    assert [
        (r.answer["m"], r["raw_model_response"]["m_question_presented"])
        for r in Results.load(path)
    ] == submissions


if __name__ == "__main__":
    pytest.main([__file__])


@pytest.mark.parametrize("labels", [{"a": "A"}, {"a": "A", "b": 2}, ["A", "B"]])
def test_matrix_item_labels_require_one_string_per_key(labels):
    with pytest.raises(QuestionCreationValidationError, match="item_labels"):
        QuestionMatrix("m", "Rate each.", ["a", "b"], ["Low", "High"], item_labels=labels)


@pytest.mark.parametrize("partial", [True, False])
def test_identical_rendered_matrix_labels_keep_distinct_answers(partial, tmp_path):
    from edsl import Model, Survey, Scenario

    q = QuestionMatrix(
        "m", "Rate each.", ["first", "second"], ["Low", "High"],
        item_labels={"first": "{{ scenario.place | verbatim }}", "second": "Paris"},
        allow_partial=partial,
    )
    path = str(tmp_path / "matrix.ep")
    Survey([q]).save(path)
    survey = Survey.load(path)
    assert survey["m"].item_labels == q.item_labels
    results = survey.by(Scenario({"place": "Paris"})).by(
        Model("test", canned_response={"m": '{"0":0,"1":1}'})
    ).run(
        disable_remote_cache=True, disable_remote_inference=True,
        cache=False, progress_bar=False, stop_on_exceptions=True,
    )
    prompt = results[0]["prompt"]["m_user_prompt"].text
    assert "0: Paris" in prompt and "1: Paris" in prompt
    assert results[0].answer["m"] == {"first": "Low", "second": "High"}


@pytest.mark.parametrize("partial", [False, True])
def test_unique_columns_are_checked_after_save_and_code_translation(partial):
    from edsl import Survey

    grid = QuestionMatrix(
        "order", "Rank the projects.", ["canal", "road", "park"], ["1", "2", "3"],
        unique_columns=True, allow_partial=partial, randomize_items=True,
    )
    saved = Survey.from_dict(Survey([grid]).to_dict())["order"]
    assert saved.unique_columns and saved.allow_partial == partial
    assert "each column at most once" in str(saved.question_presentation)
    valid = {"canal": "3", "park": "1", "road": "2"}
    assert saved._validate_answer({"answer": valid})["answer"] == valid
    assert saved._validate_answer(saved._simulate_answer())["answer"].keys() == valid.keys()
    for invalid in (dict(valid, road="3"), dict(valid, extra="1")):
        with pytest.raises(QuestionAnswerValidationError):
            saved._validate_answer({"answer": invalid})
    if partial:
        assert saved._validate_answer({"answer": {"1": 2}})["answer"] == {"road": "3"}
        with pytest.raises(QuestionAnswerValidationError):
            saved._validate_answer({"answer": {"1": 2, "0": 2}})
    else:
        with pytest.raises(QuestionAnswerValidationError):
            saved._validate_answer({"answer": {"road": "3"}})


def test_unique_columns_cannot_require_more_rows_than_options():
    with pytest.raises(QuestionCreationValidationError):
        QuestionMatrix("rank_grid", "Rank these.", ["a", "b", "c"], [1, 2], unique_columns=True)
    ordinary = QuestionMatrix("regular", "Rate each.", ["a", "b", "c"], [1, 2])
    assert "unique_columns" not in ordinary.to_dict()
    assert ordinary._validate_answer({"answer": dict.fromkeys("abc", 2)})["answer"]["c"] == 2


@pytest.mark.parametrize("partial", [False, True])
def test_rank_grid_model_uses_zero_based_codes_and_one_based_column_values(partial):
    from edsl import Model, Survey

    q = QuestionMatrix(
        "rank_grid", "Rank the projects.", ["r7", "r4", "r1"], ["1", "2", "3"],
        item_labels={"r7": "Library", "r4": "School", "r1": "Park"},
        unique_columns=True, allow_partial=partial,
    )
    response = '{"1":2}' if partial else '{"0":1,"1":2,"2":0}'
    results = Survey([q]).by(Model("test", canned_response={"rank_grid": response})).run(
        disable_remote_cache=True, disable_remote_inference=True, cache=False,
        progress_bar=False, stop_on_exceptions=True,
    )
    prompt = results[0]["prompt"]["rank_grid_user_prompt"].text
    assert "each column at most once" in prompt and "1: School" in prompt
    assert results[0].answer["rank_grid"] == (
        {"r4": "3"} if partial else {"r7": "2", "r4": "3", "r1": "1"}
    )


def test_every_column_needs_its_own_row():
    from edsl import Survey

    kwargs = dict(unique_columns=True, allow_partial=True, require_all_columns=True)
    grid = QuestionMatrix("pair", "Pick two.", ["red", "green", "blue"], ["Best", "Worst"], **kwargs)
    saved = Survey.from_dict(Survey([grid]).to_dict())["pair"]
    assert "one different row" in str(saved.question_presentation)
    assert saved._validate_answer({"answer": {"0": 1, "2": 0}})["answer"] == {
        "red": "Worst", "blue": "Best",
    }
    assert len(saved._validate_answer(saved._simulate_answer())["answer"]) == 2
    for answer in ({}, {"red": "Best"}, {"red": "Best", "blue": "Best"}):
        with pytest.raises(QuestionAnswerValidationError):
            saved._validate_answer({"answer": answer})
    for missing in ("unique_columns", "allow_partial"):
        with pytest.raises(QuestionCreationValidationError):
            QuestionMatrix("pair", "Pick two.", ["a", "b"], ["Best", "Worst"],
                           **{**kwargs, missing: False})
    with pytest.raises(QuestionCreationValidationError):
        QuestionMatrix("pair", "Pick two.", ["a", "b"], [1, 2, 3], **kwargs)
