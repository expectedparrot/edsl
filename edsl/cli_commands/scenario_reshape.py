"""Reshape a ScenarioList for longitudinal or repeated-measures studies."""

from math import isnan
from pathlib import Path

import click

from edsl.cli_shared import (
    EXIT_USAGE,
    EXIT_VALIDATION,
    error,
    load_any_object,
    output,
    raw_output_written,
    save_edsl_object,
)


def _source(path, fields, destination, sheet):
    from edsl import ScenarioList

    if destination and destination != "-":
        target = Path(destination)
        # Require an explicit format so save() cannot silently append .ep and
        # bypass the source-file guard (including through a symlink).
        if not target.suffix or (target.suffix == ".gz" and not str(target).endswith(".json.gz")):
            error("USAGE_ERROR", "Choose an explicit output suffix: .ep, .json, or .json.gz.",
                  exit_code=EXIT_USAGE)
        if target.exists() and target.samefile(path):
            error(
                "USAGE_ERROR",
                "Write the reshaped table to a separate output file.",
                exit_code=EXIT_USAGE,
            )
    if Path(path).suffix.lower() == ".xlsx":
        scenarios = ScenarioList.from_source(
            "excel", path, sheet_name=sheet, snakify=False
        )
        # Excel imports use a pandas missing-value marker. Keep JSON and .ep
        # consistent when the intermediate table has never been serialized.
        for row in scenarios:
            for field in fields:
                value = row.get(field)
                if isinstance(value, float) and isnan(value):
                    row[field] = None
    else:
        if sheet is not None:
            error(
                "USAGE_ERROR",
                "--sheet applies to an Excel .xlsx workbook.",
                exit_code=EXIT_USAGE,
            )
        scenarios = load_any_object(path, preview=True)
    if not isinstance(scenarios, ScenarioList):
        raise ValueError(f"Expected a ScenarioList, found {type(scenarios).__name__}.")
    if len(set(fields)) != len(fields):
        raise ValueError("Each input field must have a distinct name.")
    for index, row in enumerate(scenarios, 1):
        missing = [field for field in fields if field not in row]
        if missing:
            raise ValueError(
                f"Row {index} lacks fields {missing}. Available fields: {list(row)}."
            )
    return scenarios


def _receipt(result, source_count, destination):
    data = {"input_rows": source_count, "scenario_count": len(result)}
    if destination is not None:
        saved = save_edsl_object(result, destination, "ScenarioList", sync_coop=False)
        if raw_output_written(saved):
            return
        data["saved"] = saved
    output(data)


@click.command()
@click.argument("path", type=click.Path(exists=True))
@click.option(
    "--sheet",
    help="Worksheet to read from an .xlsx input. Use headers as printed by ep inspect.",
)
@click.option(
    "--id",
    "ids",
    multiple=True,
    help="Identifier column to retain. Repeat for multiple columns.",
)
@click.option(
    "--value",
    "measures",
    multiple=True,
    required=True,
    help="Column to turn into rows. Repeat in desired row order.",
)
@click.option(
    "--name-column",
    default="variable",
    show_default=True,
    help="Output field holding the original column name.",
)
@click.option(
    "--value-column",
    default="value",
    show_default=True,
    help="Output field holding the original measurement.",
)
@click.option("-o", "--output", "destination", required=True)
def unpivot(path, sheet, ids, measures, name_column, value_column, destination):
    """Make one row per observation from a workbook or a saved ScenarioList.

    \b
    ep scenarios unpivot counts.xlsx --sheet Counts --id site --value jan --value feb --name-column month --value-column count -o observations.ep
    """
    try:
        source = _source(path, (*ids, *measures), destination, sheet)
        result = source.unpivot(
            list(ids), list(measures), var_name=name_column, value_name=value_column
        )
        _receipt(result, len(source), destination)
    except Exception as exc:
        error(
            "VALIDATION_ERROR",
            str(exc),
            suggestion="Check the input fields and choose distinct output column names.",
            exit_code=EXIT_VALIDATION,
        )


@click.command()
@click.argument("path", type=click.Path(exists=True))
@click.option(
    "--sheet",
    help="Worksheet to read from an .xlsx input. Use headers as printed by ep inspect.",
)
@click.option(
    "--id",
    "ids",
    multiple=True,
    help="Group by this identifier. Repeat for a composite identifier.",
)
@click.option(
    "--name-column",
    default="variable",
    show_default=True,
    help="Input field whose values become column names.",
)
@click.option(
    "--value-column",
    default="value",
    show_default=True,
    help="Input field holding the measurements.",
)
@click.option("-o", "--output", "destination")
@click.option(
    "--check-only", is_flag=True, help="Check the mapping without writing a file."
)
def pivot(path, sheet, ids, name_column, value_column, destination, check_only):
    """Turn long records into wide rows. Report duplicate cells and fill missing cells with null."""
    from edsl.scenarios.transforms.reshape import DuplicatePivotCell

    if bool(destination) == check_only:
        error(
            "USAGE_ERROR",
            "Choose either --output or --check-only.",
            exit_code=EXIT_USAGE,
        )
    try:
        source = _source(path, (*ids, name_column, value_column), destination, sheet)
        result = source.pivot(list(ids), name_column, value_column, strict=True)
        _receipt(result, len(source), destination)
    except DuplicatePivotCell as exc:
        error(
            "DUPLICATE_PIVOT_CELL",
            str(exc),
            details=[exc.details],
            suggestion="Correct the duplicate in the source or add another --id to distinguish the readings.",
            exit_code=EXIT_VALIDATION,
        )
    except Exception as exc:
        error(
            "VALIDATION_ERROR",
            str(exc),
            suggestion="Check the input fields and the values used as output column names.",
            exit_code=EXIT_VALIDATION,
        )
