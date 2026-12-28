"""Offline calibration of respondent weights to categorical population margins."""

import csv
from pathlib import Path

import click

from edsl.cli_shared import (
    EXIT_ERROR,
    EXIT_VALIDATION,
    error,
    output,
    private_output,
    save_new_edsl_object,
)


def read_rows(path, required):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, strict=True)
        names = reader.fieldnames or []
        if len(set(names)) != len(names) or not required.issubset(names):
            raise ValueError(
                f"{path.name} needs unique headers including {sorted(required)}."
            )
        rows = list(reader)
        if not rows or any(None in row or None in row.values() for row in rows):
            raise ValueError(
                f"{path.name} is empty or contains a row of the wrong width."
            )
        return rows


def _csv_category(value, kind):
    if kind == "text":
        return value
    if kind == "boolean" and value.lower() in ("true", "false"):
        return value.lower() == "true"
    if kind == "number":
        # Parse integral labels exactly, including values above 2**53.
        try:
            return int(value)
        except ValueError:
            return float(value)
    raise ValueError(
        f"Invalid category {value!r} for category_type {kind!r}. "
        "Use text, number or boolean (true/false)."
    )


def _type_results_targets(results, targets):
    """Decode CSV cells at the boundary, preserving lexical categories like 001."""
    from edsl.results.analysis_fields import fields

    observed = {t["variable"]: set() for t in targets if not t.get("category_type")}
    if observed:
        for row in fields(results, observed):
            for kinds, value in zip(observed.values(), row):
                if isinstance(value, bool):
                    kinds.add("boolean")
                elif isinstance(value, (int, float)):
                    kinds.add("number")
                elif isinstance(value, str):
                    kinds.add("text")
    for target in targets:
        kind = target.get("category_type")
        if not kind:
            name = target["variable"]
            kinds = observed[name]
            if len(kinds) > 1:
                raise ValueError(
                    f"Mixed category types in {name}. Specify category_type "
                    "(text, number or boolean) for each target of this variable."
                )
            kind = next(iter(kinds), "text")
        target["category"] = _csv_category(target["category"], kind)


@click.command("rake")
@click.argument(
    "respondents", type=click.Path(exists=True, dir_okay=False, path_type=Path)
)
@click.option(
    "--targets",
    required=True,
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="CSV with variable,category,target_share. Shares sum to one per variable.",
)
@click.option(
    "--holdout",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="Additional target CSV to check without fitting those variables.",
)
@click.option(
    "--id-field", required=True, help="Unique respondent identifier, preserved as text."
)
@click.option(
    "--base-weight", help="Positive starting weight column. Defaults to equal weights."
)
@click.option(
    "--cap",
    required=True,
    type=click.FloatRange(min=1),
    help="Compare unbounded weights with weights capped at this multiple of their mean.",
)
@click.option(
    "--output",
    "-o",
    "destination",
    type=click.Path(dir_okay=False, path_type=Path),
    help="Write respondent ID, unbounded_weight and bounded_weight to CSV, or save weighted Results to a new .ep.",
)
def rake(respondents, targets, id_field, base_weight, cap, destination, holdout):
    """Rake one row per respondent in Results or CSV to categorical targets.

    For Results, use qualified names in the CSV variable column and --id-field.
    Mixed-type Results margins need a category_type column (text, number or
    boolean). With CSV respondents all categories are matched as text.
    """
    from edsl.results.weighting import fit
    from .results_analysis import load_results

    try:
        inputs = {f.resolve() for f in (respondents, targets, holdout) if f}
        if destination and destination.resolve() in inputs:
            raise ValueError("Use a separate output file for weights.")
        if destination and destination.suffix not in {".csv", ".ep"}:
            raise ValueError("Choose .csv for weights or .ep for weighted Results.")
        required = {"variable", "category", "target_share"}
        margins = read_rows(targets, required)
        validation = read_rows(holdout, required) if holdout else []
        options = dict(
            id_field=id_field, cap=cap, base_weight=base_weight, holdout=validation
        )
        if respondents.suffix.lower() == ".csv":
            if destination and destination.suffix == ".ep":
                raise ValueError("Saving weighted Results requires Results input.")
            rows = read_rows(
                respondents, {id_field, base_weight} if base_weight else {id_field}
            )
            unbounded, bounded, report = fit(rows, margins, **options)
            weights = zip((row[id_field] for row in rows), unbounded, bounded)
        else:
            from edsl.results.analysis_fields import fields

            results = load_results(respondents)
            _type_results_targets(results, margins + validation)
            weighted, report = results.rake(margins, **options)
            weights = fields(
                weighted,
                [id_field, "metadata.unbounded_weight", "metadata.bounded_weight"],
            )
        if destination:
            if destination.suffix == ".ep":
                report["saved"] = save_new_edsl_object(weighted, str(destination))
            else:
                with private_output(destination) as temp, temp.open(
                    "w", encoding="utf-8", newline=""
                ) as stream:
                    writer = csv.writer(stream)
                    writer.writerow([id_field, "unbounded_weight", "bounded_weight"])
                    writer.writerows(weights)
                report["saved"] = {"path": str(destination)}
        warnings = report.pop("warnings")
        output(report, warnings=warnings)
    except (ValueError, ArithmeticError, csv.Error) as exc:
        error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)
    except OSError as exc:
        error("FILE_ERROR", str(exc), exit_code=EXIT_ERROR)
