import pytest

from edsl import QuestionFreeText, Survey
from edsl.cli_commands.survey_paths import PathCase, _routes
from edsl.surveys.exceptions import SurveyError


def two_pages():
    survey = Survey([QuestionFreeText(question_name=q, question_text=q) for q in "abcdef"])
    survey.add_question_group("a", "c", "first")
    survey.add_question_group("d", "f", "second")
    return survey.randomize_question_order("before", ["a", "c"], fixed_page_slots=True)


def test_paths_follow_positions_and_keep_fixed_items_in_place():
    survey = two_pages().randomize_question_order(
        "after", ["d", "f"], fixed_page_slots=True, follow_order_of="before"
    )
    saved = Survey.from_dict(survey.to_dict())
    case = PathCase(name="paired", expected_path=[])
    paths = {"".join(labels["question_order"]) for labels, _ in _routes(saved, case)}
    assert paths == {"abcdef", "cbafed"}
    assert {"".join(saved.draw_question_plan(order_seed=i)["order"]) for i in range(12)} == paths
    case.question_order = list("abcfed")
    with pytest.raises(ValueError, match="isn't an order"):
        _routes(saved, case)
    with pytest.raises(SurveyError):
        saved.sample_questions(["d", "f"], sample_size=1)


@pytest.mark.parametrize("source,slots,questions", [
    ("missing", True, "df"), ("before", False, "df"), ("before", True, "def"),
])
def test_invalid_matched_page_leaves_the_policy_unchanged(source, slots, questions):
    survey = two_pages()
    before = survey.question_order
    with pytest.raises(SurveyError):
        survey.randomize_question_order("after", list(questions), fixed_page_slots=slots, follow_order_of=source)
    assert survey.question_order == before
