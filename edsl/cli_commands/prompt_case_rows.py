"""Bind sample respondent records to the input fields of a prompt case."""

import csv
from pathlib import Path

from edsl.cli_shared import load_any_object, read_json_file


def _read_rows(path: Path):
    if path.suffix.lower() == ".json":
        rows = read_json_file(str(path))
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise ValueError("A JSON row source must be an array of objects.")
        return rows
    if path.suffix.lower() == ".ep":
        from edsl import ScenarioList

        try:
            scenarios = load_any_object(str(path), preview=True)
        except Exception as exc:
            raise ValueError(f"Could not read ScenarioList at {path}: {exc}") from exc
        if not isinstance(scenarios, ScenarioList):
            raise ValueError("The .ep row source must contain a ScenarioList.")
        return list(scenarios)
    if path.suffix.lower() != ".csv":
        raise ValueError(
            "Use a CSV file, a JSON array of objects, or a ScenarioList .ep as --rows."
        )
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, strict=True)
        fields = reader.fieldnames or []
        if not fields or any(not f for f in fields) or len(set(fields)) != len(fields):
            raise ValueError("CSV rows need unique, nonempty column names.")
        rows = []
        for row in reader:
            if None in row or None in row.values():
                raise ValueError(
                    f"CSV record ending at line {reader.line_num} has the wrong number of fields."
                )
            rows.append(row)
    return rows


def _bind(value, row):
    if isinstance(value, list):
        return [_bind(item, row) for item in value]
    if not isinstance(value, dict):
        return value
    if "$field" in value:
        field = value["$field"]
        if len(value) != 1 or not isinstance(field, str) or not field:
            raise ValueError('Use {"$field":"column name"} for a row reference.')
        if field not in row:
            raise ValueError(
                f"Missing column {field!r}. Available columns: {', '.join(row)}."
            )
        return row[field]
    return {key: _bind(item, row) for key, item in value.items()}


def expand_prompt_cases(document, path):
    if (
        not isinstance(document, dict)
        or set(document) != {"cases"}
        or not isinstance(document["cases"], list)
        or not document["cases"]
    ):
        raise ValueError(
            'With --rows, provide a JSON object containing a nonempty "cases" array of templates.'
        )
    rows = _read_rows(path)
    if not rows:
        raise ValueError("The row source has no respondents to check.")
    cases = []
    for number, row in enumerate(rows, 1):
        try:
            cases.extend(_bind(template, row) for template in document["cases"])
        except ValueError as exc:
            raise ValueError(f"Row {number}: {exc}") from exc
    return {"cases": cases}
