"""Compare the joint trait counts in a saved panel against a recruitment sheet."""

from collections import Counter
import csv
from pathlib import Path

import click

from edsl.cli_shared import (
    EXIT_USAGE,
    EXIT_VALIDATION,
    error,
    load_any_object,
    output,
    private_output,
)


def read_plan(path, by, count_column):
    with path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source, strict=True)
        headers = reader.fieldnames or []
        if (
            not headers
            or len(headers) != len(set(headers))
            or any(not h.strip() for h in headers)
        ):
            raise ValueError("Give every CSV column a distinct, nonblank heading.")
        if count_column is None:
            candidates = [h for h in headers if h in ("target", "count")]
            if len(candidates) != 1:
                raise ValueError(
                    "Specify --count-column with the name of the target count column."
                )
            count_column = candidates[0]
        by = list(by) or [h for h in headers if h != count_column]
        if (
            count_column not in headers
            or not by
            or count_column in by
            or len(set(by)) != len(by)
            or not set(by) <= set(headers)
        ):
            raise ValueError(
                f"Use distinct --by fields and a separate --count-column from {headers}."
            )
        targets = {}
        for row in reader:
            if None in row or None in row.values():
                raise ValueError(
                    f"CSV row ending on line {reader.line_num} does not match the header."
                )
            cell = tuple(row[k] for k in by)
            count = row[count_column].strip()
            if (
                not all(v.strip() for v in cell)
                or not count.isascii()
                or not count.isdecimal()
            ):
                raise ValueError(
                    f"Expected nonblank group values and a nonnegative integer target on CSV line {reader.line_num}."
                )
            if cell in targets:
                raise ValueError(
                    f"Duplicate quota for {dict(zip(by, cell))} on CSV line {reader.line_num}. Provide one target per combination."
                )
            targets[cell] = int(count)
    return by, targets


def count_panel(panel, by):
    counts = Counter()
    for index, agent in enumerate(panel):
        cell = []
        for field in by:
            value = agent.traits.get(field)
            if not isinstance(value, (str, bool, float, int)) or not str(value).strip():
                raise ValueError(
                    f"Agent at index {index} has a missing, blank or non-scalar trait {field!r}. Check the trait name and the roster."
                )
            cell.append(str(value))
        counts[tuple(cell)] += 1
    return counts


@click.command(
    "check-quotas",
    short_help="Check panel counts against a recruitment CSV by trait combination.",
)
@click.argument("panel_path", type=click.Path(exists=True, path_type=Path))
@click.option(
    "--quotas",
    required=True,
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="CSV with one target count per trait combination.",
)
@click.option(
    "--by",
    multiple=True,
    metavar="TRAIT",
    help="Group by these traits together. Defaults to all non-count columns.",
)
@click.option(
    "--count-column",
    help="Target column name. Defaults to count or target if unambiguous.",
)
@click.option(
    "--output",
    "-o",
    "destination",
    type=click.Path(path_type=Path),
    help="Save exceptions as CSV even when quotas differ. A matching panel produces a header-only CSV.",
)
def check_quotas(panel_path, quotas, by, count_column, destination):
    """Check a local AgentList against exact quotas without changing the panel.

    Unlisted combinations have target zero. CSV group labels are matched as
    text, including case and leading zeros. A mismatch exits with code 5.
    """
    from edsl import AgentList

    if destination and (
        destination.suffix.lower() != ".csv"
        or destination.resolve() in (panel_path.resolve(), quotas.resolve())
    ):
        error(
            "USAGE_ERROR",
            "Use a separate .csv file for the exceptions.",
            exit_code=EXIT_USAGE,
        )
    try:
        by, targets = read_plan(quotas, by, count_column)
        panel = load_any_object(str(panel_path), preview=True)
        if not isinstance(panel, AgentList):
            raise ValueError("Expected a saved AgentList as the first argument.")
        actual = count_panel(panel, by)
        exceptions = []
        marginal_deltas = {trait: Counter() for trait in by}
        cells = targets.keys() | actual.keys()
        for cell in sorted(cells):
            target = targets.get(cell, 0)
            if actual[cell] != target:
                for trait, label in zip(by, cell):
                    marginal_deltas[trait][label] += actual[cell] - target
                exceptions.append(
                    {
                        "traits": dict(zip(by, cell)),
                        "target": target,
                        "actual": actual[cell],
                    }
                )
        report = {
            "by": by,
            "target_total": sum(targets.values()),
            "agent_count": len(panel),
            "cells_checked": len(cells),
            "marginals_match": {
                trait: not any(deltas.values())
                for trait, deltas in marginal_deltas.items()
            },
            "exception_count": len(exceptions),
            "exceptions": exceptions[:10] if destination else exceptions,
            "exceptions_truncated": bool(destination and len(exceptions) > 10),
        }
        if destination:
            destination.parent.mkdir(parents=True, exist_ok=True)
            with private_output(destination) as tmp, tmp.open(
                "w", encoding="utf-8", newline=""
            ) as stream:
                writer = csv.writer(stream)
                headings = (
                    [f"traits.{k}" for k in by]
                    if {"target", "actual"}.intersection(by)
                    else by
                )
                writer.writerow([*headings, "target", "actual"])
                for item in exceptions:
                    writer.writerow(
                        [*item["traits"].values(), item["target"], item["actual"]]
                    )
            report["path"] = str(destination)
    except Exception as exc:
        error(
            "VALIDATION_ERROR",
            str(exc),
            suggestion="Check the local panel, recruitment sheet and selected columns.",
            exit_code=EXIT_VALIDATION,
        )
    if exceptions:
        error(
            "QUOTA_MISMATCH",
            f"{len(exceptions)} trait combinations differ from the recruitment targets.",
            suggestion="Review the target and actual counts for the affected combinations.",
            details=[report],
            exit_code=EXIT_VALIDATION,
        )
    output(report)
