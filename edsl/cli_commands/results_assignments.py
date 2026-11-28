"""Reconcile scheduled and delivered interview counts for researcher-selected keys."""

import csv
import json
from collections import Counter
from itertools import islice
from pathlib import Path

import click

from edsl.cli_shared import EXIT_USAGE, EXIT_VALIDATION, error, output, private_output
from .job_prompt_preview import assigned_interviews
from .job_variants import field_value


def _columns(specs):
    columns = {}
    for spec in specs:
        field, separator, label = spec.partition("=")
        field = field.strip()
        heading = label.strip() if separator else field
        if field == "iteration":
            field = "iteration.iteration"
        if field in columns or not field or not heading:
            raise ValueError(
                f"Expected a distinct FIELD or FIELD=HEADING, got {spec!r}."
            )
        columns[field] = heading
    columns.setdefault("iteration.iteration", "iteration")
    headings = [heading.casefold() for heading in columns.values()]
    if len(set(headings + ["planned", "received"])) != len(headings) + 2:
        raise ValueError(
            "Use unique headings. The counts are named planned and received."
        )
    return columns


def _counts(rows, fields, *, saved):
    counts = Counter()
    for row in rows:
        iteration = row["iteration"] if saved else row.iteration
        values = [
            iteration if field == "iteration.iteration" else field_value(row, field)
            for field in fields
        ]
        # A JSON key preserves field types and compares nested values independently of key order.
        counts[
            json.dumps(values, sort_keys=True, ensure_ascii=False, allow_nan=False)
        ] += 1
    return counts


@click.command(
    "check-assignments",
    short_help="Compare delivered interviews with the planned assignments, including iterations.",
)
@click.argument("results_path", type=click.Path(exists=True, path_type=Path))
@click.option(
    "--against",
    "--jobs",
    "jobs_path",
    required=True,
    type=click.Path(exists=True, path_type=Path),
    help="Saved local Jobs file defining the interview schedule.",
)
@click.option(
    "--by",
    multiple=True,
    required=True,
    metavar="FIELD[=HEADING]",
    help="Match on this field. Repeat for agent, scenario and model identifiers. Use FIELD=HEADING to match a CSV template, including --by iteration=round for the automatic iteration column.",
)
@click.option(
    "--iterations",
    "-n",
    type=click.IntRange(min=1),
    help="Number of repeats used for the run. Defaults to the saved job setting.",
)
@click.option(
    "--output",
    "-o",
    "csv_path",
    type=click.Path(dir_okay=False, path_type=Path),
    help="Write every exception to CSV, including planned and received counts. A match produces a header-only file. A mismatch writes the CSV and exits 5.",
)
@click.option(
    "--limit",
    type=click.IntRange(min=0),
    default=20,
    show_default=True,
    help="Maximum exception rows in the JSON receipt. Long values are abbreviated there and retained in full in the CSV.",
)
def check_assignments(results_path, jobs_path, by, iterations, csv_path, limit):
    """Check coverage of selected assignment fields and iteration in local Results.

    Choose fields that distinguish the intended interviews. For example, add
    scenario.material to detect a change in the item shown at a site. The check
    includes scheduled repeats, regardless of the order in which results arrived.

    \b
    ep results check-assignments responses.ep --against study.ep -n 2 --by agent.name --by scenario.site --by scenario.material --by model.model
    ep results check-assignments responses.ep --against study.ep -n 2 --by agent.name=respondent --by scenario.site=site --by iteration=round -o exceptions.csv
    """
    from edsl.cli_shared import load_results_object
    from .results import _bounded

    try:
        columns = _columns(by)
    except ValueError as exc:
        error("USAGE_ERROR", str(exc), exit_code=EXIT_USAGE)
    if csv_path:
        target = csv_path.resolve()
        if target.suffix.lower() != ".csv" or any(
            source.resolve() in (target, *target.parents)
            for source in (jobs_path, results_path)
        ):
            error(
                "USAGE_ERROR",
                "Choose a separate .csv file outside the input packages.",
                exit_code=EXIT_USAGE,
            )
    try:
        _, interviews, _ = assigned_interviews(str(jobs_path), iterations=iterations)
        expected = _counts(interviews, columns, saved=False)
        received = _counts(
            load_results_object(str(results_path), sync_coop=False), columns, saved=True
        )
        missing = expected - received
        extra = received - expected
        keys = sorted(missing.keys() | extra.keys())

        def differences():
            for key in keys:
                yield {
                    **dict(zip(columns.values(), json.loads(key))),
                    "planned": expected[key],
                    "received": received[key],
                }

        if csv_path:
            with private_output(csv_path) as temporary, temporary.open(
                "w", newline="", encoding="utf-8"
            ) as stream:
                writer = csv.DictWriter(
                    stream, fieldnames=[*columns.values(), "planned", "received"]
                )
                writer.writeheader()
                for row in differences():
                    writer.writerow(
                        {
                            k: (
                                json.dumps(v, ensure_ascii=False)
                                if isinstance(v, (list, dict))
                                else v
                            )
                            for k, v in row.items()
                        }
                    )
        data = {
            "matches_selected_fields": not keys,
            "compared_fields": list(columns),
            "planned": sum(expected.values()),
            "received": sum(received.values()),
            "missing": sum(missing.values()),
            "extra": sum(extra.values()),
            "mismatched_keys": len(keys),
            "examples": [
                {k: _bounded(v, 240) for k, v in row.items()}
                for row in islice(differences(), limit)
            ],
            "examples_truncated": max(0, len(keys) - limit),
        }
        if csv_path:
            data["csv_path"] = str(csv_path)
            data["csv_columns"] = [*columns.values(), "planned", "received"]
    except Exception as exc:
        error(
            "VALIDATION_ERROR",
            str(exc),
            suggestion="Check the Jobs, Results, iteration count and selected assignment fields.",
            exit_code=EXIT_VALIDATION,
        )
    if keys:
        error(
            "ASSIGNMENT_MISMATCH",
            f"Found {len(keys)} assignment keys with different counts."
            + (f" Wrote all exceptions to {csv_path}." if csv_path else ""),
            suggestion="Review the planned and received counts for each exception.",
            details=[data],
            exit_code=EXIT_VALIDATION,
        )
    output(data)
