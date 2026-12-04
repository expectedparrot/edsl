"""Project saved answers into a table with one row per recorded question."""

from itertools import islice

from edsl.cli_shared import EXIT_USAGE, error


def answer_dataset(source, interviews, columns, types, answered_only, limit, sheet_by):
    from edsl import Dataset, Question
    from edsl.results.completion_summary import _answer_present

    item_fields = ("question_name", "question_type", "answer")
    fields = list(dict.fromkeys(columns or item_fields))
    requested = list(dict.fromkeys([*fields, *([sheet_by] if sheet_by else [])]))
    context = {
        field: field.split(".", 1) for field in requested if field not in item_fields
    }
    unknown = set(context).difference(source.columns) if context else set()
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
