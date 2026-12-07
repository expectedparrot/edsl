"""Project saved answers into a table with one row per recorded question."""

from itertools import islice
from edsl._persona_aliases import stored_column_name

from edsl.cli_shared import EXIT_USAGE, error


def answer_dataset(source, interviews, columns, types, answered_only, limit, sheet_by):
    from edsl import Dataset, Question
    from edsl.results.completion_summary import _answer_present

    item_fields = ("question_name", "question_type", "answer")
    fields = list(dict.fromkeys(columns or item_fields))
    requested = list(dict.fromkeys([*fields, *([sheet_by] if sheet_by else [])]))
    context = {
        field: stored_column_name(field).split(".", 1) for field in requested if field not in item_fields
    }
    available = set(source.columns) if context else set()
    unknown = {field for field in context if stored_column_name(field) not in available}
    if unknown:
        error(
            "USAGE_ERROR",
            "Unknown answer export fields: " + ", ".join(sorted(unknown)),
            suggestion="Use question_name, question_type, answer, or exact interview fields from ep results columns.",
            exit_code=EXIT_USAGE,
        )
    unrecognized = set(types).difference(Question.list_question_types())
    if unrecognized:
        error(
            "USAGE_ERROR",
            "Unknown question types: " + ", ".join(sorted(unrecognized)),
            suggestion="Use the registered question type names from ep schema list.",
            exit_code=EXIT_USAGE,
        )

    survey_types = {
        q.question_name: q.question_type
        for q in getattr(source.survey, "questions", [])
    }

    derived = set(source.created_columns)

    def records():
        for row in interviews:
            saved = row.get("question_to_attributes") or {}
            values = row.sub_dicts if context else {}
            identifiers = {
                field: values.get(group, {}).get(key)
                for field, (group, key) in context.items()
            }
            for name, answer in row.answer.items():
                if name in derived and name not in saved and name not in survey_types:
                    continue
                kind = (saved.get(name) or {}).get("question_type") or survey_types.get(
                    name
                )
                if types and kind not in types:
                    continue
                if answered_only and not _answer_present(answer):
                    continue
                yield {
                    **identifiers,
                    "question_name": name,
                    "question_type": kind,
                    "answer": answer,
                }

    values = {field: [] for field in requested}
    for record in islice(records(), limit):
        for field in requested:
            values[field].append(record[field])
    return Dataset([{field: values[field]} for field in fields]), values.get(sheet_by)


def recorded_type_warnings(source, names=()):
    """Compare per-answer type evidence with the questionnaire in the collection."""
    from collections import Counter, defaultdict

    from edsl import Results

    if not isinstance(source, Results):
        return []

    selected = set(names)
    stored = {
        question.question_name: question.question_type
        for question in getattr(source.survey, "questions", [])
    }
    recorded = defaultdict(Counter)
    for row in source:
        metadata = row.get("question_to_attributes") or {}
        for name in row.answer:
            if selected and name not in selected:
                continue
            kind = (metadata.get(name) or {}).get("question_type")
            if kind:
                recorded[name][kind] += 1

    differences = {
        name: {"survey_type": stored.get(name), "recorded_type_counts": dict(counts)}
        for name, counts in recorded.items()
        if any(kind != stored.get(name) for kind in counts)
    }
    if not differences:
        return []
    return [
        {
            "code": "RECORDED_QUESTION_TYPE_MISMATCH",
            "message": "Some interviews record a different question type from the saved survey. "
            "Use the type recorded for each answer when selecting responses.",
            "questions": differences,
            "suggestion": "Use ep results export --long with --question-type TYPE. "
            "Add --answered-only for nonblank responses. See ep results export --help.",
        }
    ]
