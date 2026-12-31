"""Rank order is preserved across the native answer and live form boundary."""

import pytest

from edsl import QuestionRank, Survey
from edsl.workflows.live import validate_answers, validate_browser_survey


def ranking(**kwargs):
    return QuestionRank(
        question_name="ranking",
        question_text="Rank your choices",
        question_options=["A", "B", "Unmatched"],
        use_code=False,
        **kwargs
    ).to_survey()


def test_rank_accepts_literal_order_and_fixed_partial_ranking():
    survey = ranking()
    validate_browser_survey(survey)
    assert validate_answers(survey, {"ranking": ["B", "Unmatched", "A"]}) == {
        "ranking": ["B", "Unmatched", "A"]
    }
    assert validate_answers(ranking(num_selections=2), {"ranking": ["B", "A"]}) == {
        "ranking": ["B", "A"]
    }


@pytest.mark.parametrize("use_code,answer", [(False, ["B", "A"]), (True, [1, 0])])
def test_rank_survey_roundtrip_preserves_answer_vocabulary(use_code, answer):
    original = QuestionRank(
        question_name="ranked",
        question_text="Rank",
        question_options=["A", "B"],
        use_code=use_code,
    ).to_survey()
    restored = Survey.from_dict(original.to_dict())
    assert restored.questions[0].use_code is use_code
    assert (
        restored.questions[0].response_model.model_validate({"answer": answer}).answer
        == answer
    )
    assert restored.to_dict() == original.to_dict()
    opposite = [1, 0] if not use_code else ["B", "A"]
    with pytest.raises(Exception):
        restored.questions[0].response_model.model_validate({"answer": opposite})


def test_legacy_rank_without_use_code_retains_code_default():
    data = ranking().questions[0].to_dict()
    data.pop("use_code")
    assert QuestionRank.from_dict(data).use_code is True


@pytest.mark.parametrize(
    "value",
    [
        ["A", "A", "B"],
        ["A"],
        ["A", "B", "C"],
        [0, 1, 2],
        [True, "A", "B"],
        "A,B,Unmatched",
    ],
)
def test_rank_does_not_repair_invalid_live_answers(value):
    with pytest.raises(ValueError):
        validate_answers(ranking(), {"ranking": value})


def test_rank_rejects_unimplemented_variable_length_presentation():
    with pytest.raises(ValueError, match="fixed number"):
        validate_browser_survey(ranking(permissive=True))
