"""Recognize a list-valued prior answer used as a single matrix row."""

import re


def matrix_row_warnings(survey, question_name=None):
    warnings = []
    list_sources = set()
    for question in survey.questions:
        name = question.question_name
        if question.question_type in {"checkbox", "list", "rank", "top_k"}:
            list_sources.add(name)
        if question.question_type != "matrix" or question_name not in (None, name):
            continue
        rows = question.question_items
        if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], str):
            continue
        match = re.fullmatch(r"\s*\{\{\s*(\w+)\.answer\s*\}\}\s*", rows[0])
        if match and match[1] in list_sources:
            warnings.append({
                "code": "NESTED_MATRIX_ROWS",
                "question": name,
                "source_question": match[1],
                "message": f"{name!r} places the entire answer to {match[1]!r} in a single matrix row. Each selected item needs its own row for ratings.",
                "suggestion": "Set question_items to the template string shown in patch. Apply it with ep surveys update-question SURVEY QUESTION --patch JSON.",
                "patch": {"question_items": rows[0].strip()},
            })
    return warnings
