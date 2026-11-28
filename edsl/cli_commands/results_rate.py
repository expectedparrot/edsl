"""Calculate a response percentage with its denominator from saved Results."""

import csv
import json
from math import isfinite
from pathlib import Path

import click

from edsl.cli_shared import (
    EXIT_USAGE,
    EXIT_VALIDATION,
    error,
    load_results_object,
    output,
    private_output,
)


def response_rates(results, column, group_by, value, filter_expr):
    columns = list(dict.fromkeys([*group_by, column]))
    available = set(results.columns)
    if results.survey is not None:
        available.update(f"answer.{name}" for name in results.survey.question_names)
    unknown = [name for name in columns if name not in available]
    if unknown:
        raise ValueError(
            f"Unknown Results columns: {unknown}. Use ep results columns --file to see qualified names."
        )

    groups = {}
    if not group_by:
        groups[()] = {"total": 0, "answered": 0, "matched": 0}
    selected = results.filter(filter_expr) if filter_expr else results
    parts = {name: name.split(".", 1) for name in columns}
    for record in selected:
        fields = record.sub_dicts
        row = {
            name: fields[namespace].get(key) for name, (namespace, key) in parts.items()
        }
        labels = [row[name] for name in group_by]
        if any(isinstance(label, (list, dict)) for label in labels):
            raise ValueError(
                "Group by scalar fields such as a branch, model or condition."
            )
        # Python treats True and 1 as the same key. Keep distinct JSON categories.
        key = tuple((isinstance(label, bool), label) for label in labels)
        if key not in groups:
            groups[key] = {
                **dict(zip(group_by, labels)),
                "total": 0,
                "answered": 0,
                "matched": 0,
            }
        counts = groups[key]
        counts["total"] += 1
        answer = row[column]
        if answer is None:
            continue
        counts["answered"] += 1
        choices = answer if isinstance(answer, list) else [answer]
        if any(isinstance(choice, (dict, list)) for choice in choices):
            raise ValueError(
                f"{column} contains structured answers. Choose a scalar answer or a flat list of choices."
            )
        if any(
            isinstance(choice, bool) == isinstance(value, bool) and choice == value
            for choice in choices
        ):
            counts["matched"] += 1
    for counts in groups.values():
        counts["percent"] = (
            100 * counts["matched"] / counts["answered"] if counts["answered"] else None
        )
    return list(groups.values())


@click.command(
    "rate", short_help="Group percentages for single answers or checkbox choices."
)
@click.argument("file_path", type=click.Path(exists=True))
@click.option(
    "--column",
    required=True,
    metavar="ANSWER_COLUMN",
    help="Qualified answer column, e.g. answer.approved.",
)
@click.option(
    "--value",
    help="Answer or checkbox label as literal text, preserving leading zeros.",
)
@click.option("--value-json", help="Match a typed scalar such as 0 or false.")
@click.option(
    "--group-by",
    multiple=True,
    metavar="COLUMN",
    help="Return rates by this qualified field. Repeat for joint groups.",
)
@click.option(
    "--filter", "filter_expr", help="Filter result rows before computing rates."
)
@click.option(
    "--output",
    "-o",
    "output_path",
    type=click.Path(path_type=Path),
    help="Save all groups as a CSV instead of printing rows.",
)
@click.option(
    "--report-column",
    multiple=True,
    nargs=2,
    metavar="FIELD HEADING",
    help="Write this field under this CSV heading. Repeat in output order. Fields are the group columns, total, answered, matched, and percent.",
)
def results_rate(
    file_path,
    column,
    value,
    value_json,
    group_by,
    filter_expr,
    output_path,
    report_column,
):
    """Report counts and percent matching an answer among non-null replies.

    Each result row counts once. For checkbox answers, match if the label is
    selected. An empty list is an answered row with no selections.
    """
    if (value is None) == (value_json is None):
        error(
            "USAGE_ERROR",
            "Supply exactly one of --value TEXT or --value-json JSON.",
            exit_code=EXIT_USAGE,
        )
    if not column.startswith("answer.") or len(set(group_by)) != len(group_by):
        error(
            "USAGE_ERROR",
            "Use an answer.* column and distinct --group-by fields.",
            exit_code=EXIT_USAGE,
        )
    if output_path and (
        output_path.suffix.lower() != ".csv"
        or output_path.resolve() == Path(file_path).resolve()
    ):
        error(
            "USAGE_ERROR",
            "Choose a separate .csv file for --output.",
            exit_code=EXIT_USAGE,
        )
    fields = [*group_by, "total", "answered", "matched", "percent"]
    requested = report_column or [(field, field) for field in fields]
    if report_column:
        if not output_path:
            error(
                "USAGE_ERROR",
                "Supply --output FILE.csv to label the report columns.",
                exit_code=EXIT_USAGE,
            )
        headings = [label.strip() for _, label in requested]
        if (
            any(key not in fields for key, _ in requested)
            or not all(headings)
            or len(set(headings)) != len(headings)
        ):
            error(
                "USAGE_ERROR",
                f"Choose fields from {fields} and give each output column a distinct nonblank heading.",
                exit_code=EXIT_USAGE,
            )
    if value_json is not None:
        try:
            value = json.loads(value_json)
        except ValueError:
            error(
                "USAGE_ERROR",
                "Expected a JSON scalar for --value-json.",
                exit_code=EXIT_USAGE,
            )
        if (
            value is None
            or isinstance(value, (list, dict))
            or (isinstance(value, float) and not isfinite(value))
        ):
            error(
                "USAGE_ERROR",
                "Choose a text, finite numeric or boolean answer value.",
                exit_code=EXIT_USAGE,
            )
    try:
        rows = response_rates(
            load_results_object(file_path), column, group_by, value, filter_expr
        )
        receipt = {
            "column": column,
            "value": value,
            "group_by": list(group_by),
            "group_count": len(rows),
        }
        if output_path:
            output_path.parent.mkdir(parents=True, exist_ok=True)
            with private_output(output_path) as temporary, temporary.open(
                "w", newline="", encoding="utf-8"
            ) as stream:
                writer = csv.writer(stream)
                writer.writerow([label for _, label in requested])
                writer.writerows([row[key] for key, _ in requested] for row in rows)
            receipt["path"] = str(output_path)
        else:
            receipt["rows"] = rows
        output(receipt)
    except Exception as exc:
        error(
            "VALIDATION_ERROR",
            str(exc),
            suggestion="Check the Results columns, filter, and destination.",
            exit_code=EXIT_VALIDATION,
        )
