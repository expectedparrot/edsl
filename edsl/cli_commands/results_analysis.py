"""Offline scoring, categorical comparisons and weight diagnostics."""

from contextlib import contextmanager
from pathlib import Path

import click

from edsl.cli_shared import (
    EXIT_ERROR,
    EXIT_VALIDATION,
    error,
    load_json_object,
    load_results_object,
    output,
    save_new_edsl_object,
)
from .results_csv import write_csv

_INPUT = click.Path(exists=True, dir_okay=False, path_type=Path)


def load_results(path):
    try:
        return load_results_object(str(path), sync_coop=False)
    except Exception as exc:
        raise ValueError(f"Cannot read Results from {path}: {exc}") from exc


@contextmanager
def _analysis():
    try:
        yield
    except (ValueError, ArithmeticError) as exc:
        error("VALIDATION_ERROR", str(exc), exit_code=EXIT_VALIDATION)
    except OSError as exc:
        error("FILE_ERROR", str(exc), exit_code=EXIT_ERROR)


def _save_item_scores(destination, rows):
    if destination.suffix != ".csv":
        raise ValueError("Choose .ep for scored Results or .csv for item scores.")
    headers = [
        "result_index",
        "id",
        "question",
        "status",
        "earned",
        "possible",
        "total_earned",
        "total_possible",
        "fraction",
    ]
    records = (
        (
            r["result_index"],
            r.get("id"),
            name,
            item["status"],
            item["earned"],
            item["possible"],
            r["earned"],
            r["possible"],
            r["fraction"],
        )
        for r in rows
        for name, item in r["items"].items()
    )
    return {"path": str(destination), **write_csv(destination, headers, records)}


@click.command()
@click.argument("file", type=_INPUT)
@click.option(
    "--key",
    "--answer-key",
    required=True,
    help="JSON object or file mapping question names to scoring rules.",
)
@click.option(
    "--id-field", help="Include a qualified identifier column with the row scores."
)
@click.option(
    "--limit",
    type=click.IntRange(min=0),
    default=20,
    show_default=True,
    help="Preview at most this many rows. Files include all rows.",
)
@click.option(
    "-o",
    "--output",
    "destination",
    type=click.Path(dir_okay=False, path_type=Path),
    help="Save a new scored .ep or an item-level .csv.",
)
def score(file, key, id_field, limit, destination):
    """Grade saved answers by exact value, alternatives, checkbox set or rubric."""
    with _analysis():
        results = load_results(file)
        answer_key = load_json_object(key)
        if destination and destination.suffix == ".ep":
            scored, report = results.with_scores(answer_key, id_field=id_field)
            report["saved"] = save_new_edsl_object(scored, str(destination))
        else:
            report = results.score(answer_key, id_field=id_field)
            if destination:
                try:
                    key_path = Path(key).resolve(strict=True)
                except OSError:
                    key_path = None  # Inline JSON, possibly longer than a filename.
                if destination.resolve() in (file.resolve(), key_path):
                    raise ValueError(
                        "Choose an output separate from the Results and key."
                    )
                report["saved"] = _save_item_scores(destination, report["rows"])
        rows = report["rows"]
        report.update(rows=rows[:limit], truncated=len(rows) > limit)
        output(report)


@click.command()
@click.argument("file", type=_INPUT)
@click.option("--reference", required=True, help="Qualified reference label column.")
@click.option(
    "--prediction", required=True, help="Qualified predicted label column in FILE."
)
@click.option(
    "--against", type=_INPUT, help="Read reference labels from separate Results."
)
@click.option(
    "--on",
    multiple=True,
    help="Shared unique key for --against. Repeat for composite keys.",
)
@click.option(
    "--weight", help="Also calculate weighted metrics using this column in FILE."
)
def classification(file, reference, prediction, against, on, weight):
    """Report accuracy, confusion counts, precision, recall, F1 and coverage."""
    with _analysis():
        gold = load_results(against) if against else None
        report = load_results(file).classification(
            reference, prediction, against=gold, on=on, weight=weight
        )
        warnings = []
        if report["unmatched_predictions"] or report["unmatched_references"]:
            warnings.append("Some matching keys occur in only one source.")
        if report["incomplete_pairs"]:
            warnings.append("Pairs missing either label were excluded.")
        output(report, warnings=warnings)


@click.command()
@click.argument("file", type=_INPUT)
@click.option(
    "--column", "columns", multiple=True, help="Repeat for one rating column per rater."
)
@click.option("--rating", help="Long format label column.")
@click.option("--rater", help="Long format rater identifier.")
@click.option(
    "--on",
    multiple=True,
    help="Long format item identifier. Repeat for composite keys.",
)
def agreement(file, columns, rating, rater, on):
    """Measure pairwise agreement, Cohen's kappa and complete-panel Fleiss' kappa."""
    with _analysis():
        report = load_results(file).agreement(
            columns, rating=rating, rater=rater, on=on
        )
        warnings = []
        if report["complete_items"] < report["items"]:
            warnings.append(
                "Cohen's kappa uses available pairs. Fleiss' kappa uses complete items only."
            )
        output(report, warnings=warnings)


@click.command()
@click.argument("file", type=_INPUT)
@click.option(
    "--weight", required=True, help="Qualified column of nonnegative weights."
)
@click.option(
    "--column", help="Numeric column to summarize over nonmissing observations."
)
def weights(file, weight, column):
    """Report weight dispersion, effective sample size and an optional weighted mean."""
    with _analysis():
        output(load_results(file).weight_summary(weight, column=column))
