"""Generate a local, unregistered gallery with one example of each paper question."""

from pathlib import Path

from edsl import QuestionDropdown, QuestionEdit, QuestionNumerical, Survey
from edsl.questions.register_questions_meta import RegisterQuestionsMeta


def gallery():
    kinds = """
    survey_message edit free_text markdown
    multiple_choice yes_no likert_five linear_scale checkbox
    dropdown top_k rank matrix checkbox_matrix matrix_with_text
    multiple_choice_with_other checkbox_with_other
    numerical digits numerical_range date date_time email url list
    budget distribution demand dict extract pydantic
    """
    registry = RegisterQuestionsMeta.question_types_to_classes()
    custom = {
        "survey_message": registry["survey_message"](
            question_name="intro",
            question_text="Each example is independent. Use fictional information when trying these questions.",
        ),
        "list": registry["list"](
            question_name="items",
            question_text="Which three foods would you pack for a picnic?",
            max_list_items=3,
        ),
        "markdown": registry["markdown"](
            question_name="notes",
            question_text="Write a Markdown heading followed by a short list.",
        ),
        "free_text": registry["free_text"](
            question_name="feedback",
            question_text="What would make the notice easier to understand?",
        ),
        "distribution": registry["distribution"](
            question_name="forecast",
            question_text="How likely is each outcome for next week's attendance?",
            question_options=["Fewer visitors", "Same attendance", "More visitors"],
        ),
        "dropdown": QuestionDropdown(
            question_name="city",
            question_text="Which city would you visit?",
            question_options=["Boston", "Chicago", "Seattle"],
        ),
        "edit": QuestionEdit(
            question_name="revision",
            question_text="Edit this notice for clarity and correct any errors.",
            text_to_edit="The library are extending its hours on Fridays. Starting next week, students can borrow books until until 8 pm. Please your bring library card.",
        ),
        "digits": QuestionNumerical(
            question_name="digits",
            question_text="How many books did the library lend yesterday?",
            min_value=0,
            max_value=999,
        ),
        "numerical": QuestionNumerical(
            question_name="hours",
            question_text="How many hours did you read last week?",
            min_value=0,
            max_value=168,
        ),
    }
    questions = []
    for kind in kinds.split():
        q = custom[kind] if kind in custom else registry[kind].example()
        q.question_name = "sample_" + kind
        label = "numerical (digit grid)" if kind == "digits" else kind
        q.question_text = f"{label}    /    {q.question_text}"
        questions.append(q)
    return Survey(questions), {"questions": {"sample_digits": {"paper": {"digits": 3}}}}


if __name__ == "__main__":
    survey, schema = gallery()
    survey.to_pdf(
        Path("paper-question-gallery.pdf"),
        title="Paper question gallery",
        humanize_schema=schema,
    )
