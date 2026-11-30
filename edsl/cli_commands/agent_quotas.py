"""Audit or sample a panel using joint recruitment quotas."""

from collections import Counter, defaultdict
import csv
import random
from pathlib import Path

import click

from edsl.cli_shared import (
    EXIT_ERROR,
    EXIT_USAGE,
    EXIT_VALIDATION,
    error,
    load_any_object,
    output,
    private_output,
    save_edsl_object,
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


def panel_cells(panel, by):
    for index, agent in enumerate(panel):
        cell = []
        for field in by:
            value = agent.traits.get(field)
            if not isinstance(value, (str, bool, float, int)) or not str(value).strip():
                raise ValueError(
                    f"Agent at index {index} has a missing, blank or non-scalar trait {field!r}. Check the trait name and the roster."
                )
            cell.append(str(value))
        yield tuple(cell)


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
        actual = Counter(panel_cells(panel, by))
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


@click.command(
    "sample-quotas", short_help="Draw a seeded panel to match a recruitment CSV."
)
@click.argument("panel_path", type=click.Path(exists=True, path_type=Path))
@click.option(
    "--quotas",
    required=True,
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="CSV with the number of roster members to draw per trait combination.",
)
@click.option(
    "--by",
    multiple=True,
    metavar="TRAIT",
    help="Group by these traits together. Defaults to all non-count columns.",
)
@click.option(
    "--count-column", help="Target column. Defaults to count or target if unambiguous."
)
@click.option(
    "--seed",
    required=True,
    help="Text seed. Reuse with the same ordered roster to reproduce a draw.",
)
@click.option(
    "--output",
    "-o",
    "destination",
    required=True,
    type=click.Path(dir_okay=False, path_type=Path),
    help="Separate .ep AgentList for the selected members.",
)
def sample_quotas(panel_path, quotas, by, count_column, seed, destination):
    """Sample roster entries without replacement within each joint quota cell.

    Unlisted cells have target zero. The selected members keep their original
    order, traits and interview instructions. If any cell is too small, report
    the shortages and leave the destination untouched.
    """
    from edsl import AgentList

    if (
        destination.suffix != ".ep"
        or destination.resolve().is_relative_to(panel_path.resolve())
        or destination.resolve() == quotas.resolve()
    ):
        error(
            "USAGE_ERROR",
            "Use a separate .ep file for the sample.",
            exit_code=EXIT_USAGE,
        )
    try:
        by, targets = read_plan(quotas, by, count_column)
        panel = load_any_object(str(panel_path), preview=True)
        if not isinstance(panel, AgentList):
            raise ValueError("Expected a saved AgentList as the first argument.")
        pools = defaultdict(list)
        for index, cell in enumerate(panel_cells(panel, by)):
            if cell in targets:
                pools[cell].append(index)
        shortages = [
            {
                "traits": dict(zip(by, cell)),
                "target": target,
                "available": len(pools[cell]),
                "shortfall": target - len(pools[cell]),
            }
            for cell, target in targets.items()
            if len(pools[cell]) < target
        ]
        if shortages:
            error(
                "INSUFFICIENT_ROSTER",
                f"{len(shortages)} recruitment cells have too few available members.",
                suggestion="Recruit more members in the listed cells or revise the targets.",
                details=shortages,
                exit_code=EXIT_VALIDATION,
            )
        rng = random.Random(seed)
        selected = sorted(
            index
            for cell in sorted(targets)
            for index in rng.sample(pools[cell], targets[cell])
        )
        sample = AgentList(
            [panel[index] for index in selected],
            codebook=panel._codebook,
            traits_presentation_template=panel._traits_presentation_template,
        )
    except Exception as exc:
        error(
            "VALIDATION_ERROR",
            str(exc),
            suggestion="Check the roster and recruitment sheet.",
            exit_code=EXIT_VALIDATION,
        )

    try:
        saved = save_edsl_object(sample, str(destination), object_type="AgentList")
    except Exception as exc:
        error(
            "SAVE_ERROR",
            str(exc),
            suggestion="Check that the destination is writable and any existing file is a valid AgentList package.",
            exit_code=EXIT_ERROR,
        )
    output(
        {
            "by": by,
            "seed": seed,
            "roster_count": len(panel),
            "sample_count": len(sample),
            "quota_cells": len(targets),
            "saved": saved,
        }
    )
