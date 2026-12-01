"""Source features with a demonstrated mismatch in a native EDSL question type."""

from dataclasses import dataclass


@dataclass(frozen=True)
class QSFDiagnostic:
    source_id: str
    feature: str
    message: str
    category: str = "import_review"


def native_question_gaps(question, raw):
    """Report question-level limitations even when several apply to the same source."""
    if question.type == "matrix_single" and raw.get("Selector") == "Likert":
        settings = question.validation.raw if question.validation else {}
        if (
            len(question.choices) > 1
            and isinstance(settings, dict)
            and settings.get("Type") in (None, "None")
            and str(settings.get("ForceResponse")).upper() == "OFF"
        ):
            yield QSFDiagnostic(
                question.id,
                "OptionalMatrixRows",
                "The source permits unanswered rows. Native QuestionMatrix requires "
                "all row keys, including in permissive mode.",
                "native_gap",
            )

    if raw.get("QuestionType") == "RO":
        flag = "TextEntry"
        feature = "RankChoiceTextEntry"
        message = "QuestionRank has no per-choice response field for these source IDs"
    elif question.type == "multi_choice":
        flag = "ExclusiveAnswer"
        feature = "ExclusiveCheckboxChoice"
        message = (
            "QuestionCheckBox cannot enforce these choices standing alone in "
            "model answers. Humanize supports exclusive_options. Source IDs"
        )
    else:
        return
    choices = raw.get("Choices") or {}
    entries = choices.items() if isinstance(choices, dict) else enumerate(choices)
    marked = [
        str(cid)
        for cid, choice in entries
        if isinstance(choice, dict)
        and str(choice.get(flag)).lower() in ("true", "on", "1", "yes")
    ]
    if marked:
        yield QSFDiagnostic(
            question.id, feature, f"{message}: {', '.join(marked)}", "native_gap"
        )
