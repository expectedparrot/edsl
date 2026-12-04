"""Compare multiplicities of researcher-selected fields in actual interview schedules."""

import csv
import json
from collections import Counter
from contextlib import ExitStack
from itertools import chain
from pathlib import Path

import click

from edsl.cli_shared import (
    EXIT_ERROR,
    EXIT_USAGE,
    EXIT_VALIDATION,
    error,
    output,
    private_output,
)
from .job_prompt_preview import assigned_interviews
from .job_variants import assignment_group_key, field_value


def _counts(path, fields):
    counts = Counter()
    try:
        _, interviews, _ = assigned_interviews(path)
        for position, interview in enumerate(interviews):
            try:
                values = [field_value(interview, field) for field in fields]
                key = assignment_group_key(values)
            except (ValueError, TypeError) as exc:
                raise ValueError(f"Interview {position}: {exc}") from exc
            counts[key] += 1
    except Exception as exc:
        raise ValueError(f"{path}: {exc}") from exc
    return counts


def _compare(candidate, expected, fields, limit, writer):
    actual = _counts(candidate, fields)
    changed = 0
    examples = []
    # Reference order first, followed by groups seen only in the proposed job.
    for key in chain(expected, (key for key in actual if key not in expected)):
        before, after = expected[key], actual[key]
        if before == after:
            continue
        changed += 1
        values = json.loads(key)
        if len(examples) < limit:
            examples.append(
                {
                    "values": dict(zip(fields, values)),
                    "reference_count": before,
                    "candidate_count": after,
                }
            )
        if writer is not None:
            cells = [
                (
                    json.dumps(value, ensure_ascii=False)
                    if isinstance(value, (list, dict))
                    else value
                )
                for value in values
            ]
            writer.writerow([candidate, *cells, before, after])
    return {
        "candidate": str(candidate),
        "planned_interviews": sum(actual.values()),
        "matches": changed == 0,
        "different_groups": changed,
        "differences": examples,
        "truncated": changed > len(examples),
    }


@click.command(
    "compare-assignments",
    short_help="Compare scheduled interview counts by reviewer, case, model setting or other assignment fields.",
)
@click.argument("reference", type=click.Path(exists=True, path_type=Path))
@click.argument(
    "candidates", nargs=-1, required=True, type=click.Path(exists=True, path_type=Path)
)
@click.option(
    "--by",
    "fields",
    required=True,
    multiple=True,
    metavar="FIELD",
    help="Count interviews jointly by these fields. Repeat for each assignment field.",
)
@click.option(
    "--csv",
    "csv_path",
    type=click.Path(dir_okay=False, path_type=Path),
    help="Write every differing group with candidate path, selected fields, reference_count and candidate_count.",
)
@click.option(
    "--heading",
    "headings",
    multiple=True,
    nargs=2,
    metavar="COLUMN LABEL",
    help="Give a CSV column a handoff label, e.g. --heading agent.name reviewer. Repeat as needed.",
)
@click.option(
    "--limit",
    type=click.IntRange(min=0),
    default=10,
    show_default=True,
    help="Maximum examples per candidate in stdout. The CSV includes every difference.",
)
def compare_assignments(reference, candidates, fields, csv_path, headings, limit):
    """Compare scheduled work across local Jobs. Row order is ignored and repeats count.

    Use ep jobs variants FILE to discover field names. Include iteration or
    treatment.condition in --by if the round or assigned treatment matters.
    Equality covers only the selected fields. No interviews are run.
    """
    if len(set(fields)) != len(fields):
        error("USAGE_ERROR", "Specify each --by field only once.", exit_code=EXIT_USAGE)
    columns = ["candidate", *fields, "reference_count", "candidate_count"]
    aliases = dict(headings)
    if headings and (
        not csv_path or len(aliases) != len(headings) or aliases.keys() - set(columns)
    ):
        error(
            "USAGE_ERROR",
            "Use --heading once per selected column with --csv.",
            suggestion="CSV columns are: " + ", ".join(columns),
            exit_code=EXIT_USAGE,
        )
    labels = [aliases.get(column, column) for column in columns]
    if any(not label.strip() for label in labels) or len(labels) != len(set(labels)):
        error(
            "USAGE_ERROR",
            "CSV headings must be distinct and nonblank.",
            exit_code=EXIT_USAGE,
        )
    if csv_path:
        dest = csv_path.resolve()
        for source in (reference, *candidates):
            if source.resolve() in dest.parents or (
                dest.exists() and source.samefile(dest)
            ):
                error(
                    "USAGE_ERROR",
                    "Choose a CSV separate from all input jobs.",
                    exit_code=EXIT_USAGE,
                )
    try:
        expected = _counts(reference, fields)
        with ExitStack() as stack:
            writer = None
            if csv_path:
                temporary = stack.enter_context(private_output(csv_path))
                stream = stack.enter_context(
                    temporary.open("w", newline="", encoding="utf-8")
                )
                writer = csv.writer(stream)
                writer.writerow(labels)
            reports = [
                _compare(path, expected, fields, limit, writer) for path in candidates
            ]
    except OSError as exc:
        error("IO_ERROR", str(exc), exit_code=EXIT_ERROR)
    except ValueError as exc:
        error(
            "VALIDATION_ERROR",
            str(exc),
            suggestion="List assignment fields with ep jobs variants FILE.",
            exit_code=EXIT_VALIDATION,
        )

    report = {
        "reference": str(reference),
        "reference_interviews": sum(expected.values()),
        "by": fields,
        "all_match": all(row["matches"] for row in reports),
        "comparisons": reports,
    }
    if csv_path:
        report["saved"] = {
            "path": str(csv_path),
            "columns": labels,
            "rows": sum(row["different_groups"] for row in reports),
        }
    output(report)
