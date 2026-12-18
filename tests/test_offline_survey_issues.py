"""A survey offline interviews can't run lists every reason, in a form callers can read."""

import pytest

from edsl import (
    QuestionFileUpload,
    QuestionFreeText,
    QuestionLinearScale,
    QuestionMatrix,
    QuestionMultipleChoice,
    Survey,
)
from edsl.surveys.offline.snapshot import OfflineSurveyError, snapshot


def issues(survey):
    with pytest.raises(OfflineSurveyError) as raised:
        snapshot(survey, survey_id="x")
    # Still a ValueError, whose text is the messages, one per line
    assert isinstance(raised.value, ValueError)
    assert str(raised.value) == "\n".join(i["message"] for i in raised.value.issues)
    return [
        {k: v for k, v in issue.items() if k != "message"}
        for issue in raised.value.issues
    ]


def test_lists_every_survey_and_question_problem():
    survey = Survey(
        [
            QuestionMultipleChoice(
                question_name="drink",
                question_text="Drink?",
                question_options=["Tea", "Coffee", "None of these"],
            ),
            QuestionLinearScale(
                question_name="scale",
                question_text="Scale?",
                question_options=[1, 2, 3],
            ),
            QuestionMatrix(
                question_name="rate",
                question_text="Rate?",
                question_items=["x", "y"],
                question_options=[1, 2],
                randomize_items=True,
            ),
            QuestionFileUpload(question_name="upload", question_text="Upload?"),
        ],
        questions_to_randomize=["drink"],
        options_to_pin={"drink": ["None of these"]},
    ).randomize_scale_direction("scale")
    assert issues(survey) == [
        {"code": "survey_setting", "question": None, "setting": "options_to_pin"},
        {
            "code": "survey_setting",
            "question": None,
            "setting": "scale_direction_randomization",
        },
        {"code": "question_setting", "question": "rate", "setting": "randomize_items"},
        {
            "code": "question_type",
            "question": "upload",
            "setting": "question_type",
            "question_type": "file_upload",
        },
    ]


def test_options_from_an_earlier_answer():
    likes = QuestionMultipleChoice(
        question_name="likes", question_text="Likes?", question_options=["a", "b"]
    )
    favorite = QuestionMultipleChoice(
        question_name="favorite",
        question_text="Favorite?",
        question_options="{{ likes.answer }}",
    )
    assert issues(Survey([likes, favorite])) == [
        {
            "code": "options_templated",
            "question": "favorite",
            "setting": "question_options",
        }
    ]


def test_plan_problems_name_their_question():
    likes = QuestionMultipleChoice(
        question_name="likes", question_text="Likes?", question_options=["a", "b"]
    )
    rest = [
        QuestionFreeText(question_name=n, question_text=f"{n}?") for n in "bcd"
    ]
    rule = Survey([likes, *rest]).add_rule(
        "likes", "{{ likes.answer }}.startswith('a')", "c"
    )
    assert issues(rule) == [
        {"code": "rule_unsupported", "question": "likes", "setting": None}
    ]
    shuffled = (
        Survey([likes, *rest])
        .randomize_question_order("block", ["c", "d"])
        .add_rule("likes", "{{ likes.answer }} == 'a'", "b")
    )
    assert issues(shuffled) == [
        {"code": "branching_with_shuffle", "question": None, "setting": None}
    ]
