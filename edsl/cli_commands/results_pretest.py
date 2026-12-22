"""Local survey response and scale diagnostics."""

import csv
import hashlib
import json
import math
import statistics
from collections import Counter
from pathlib import Path

import click

from edsl.cli_shared import (
    EXIT_VALIDATION,
    error,
    load_json_object,
    load_results_object,
    output,
)


def _source_options(command):
    command = click.option(
        "--source-type",
        type=click.Choice(
            [
                "human",
                "simulated-behavioral",
                "simulated-cognitive",
                "benchmark",
                "unspecified",
            ]
        ),
        default="unspecified",
        help="Researcher's declaration for this one file. Never inferred.",
    )(command)
    command = click.option(
        "--against",
        type=click.Path(exists=True, dir_okay=False),
        help="Require a matching stored Survey in Results.",
    )(command)
    return click.argument(
        "file_path", type=click.Path(exists=True, dir_okay=False, path_type=Path)
    )(command)


def _read(file_path, against, source_type):
    from edsl.surveys.questionnaire_review import source_digest
    from .results import _survey_differences
    from .results_outcomes import recorded_questions
    from .surveys import _load_survey

    digest = hashlib.sha256()
    with file_path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    source = {
        "path": str(file_path),
        "sha256": digest.hexdigest(),
        "declared_type": source_type,
        "survey_digest": None,
    }
    if file_path.suffix.lower() == ".csv":
        if against:
            raise ValueError(
                "A CSV has no stored survey to verify. Use Results for --against."
            )
        with file_path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream, strict=True)
            fields = reader.fieldnames or []
            if (
                not fields
                or len(set(fields)) != len(fields)
                or any(not f.strip() for f in fields)
            ):
                raise ValueError("Expected unique nonempty CSV column names.")
            rows = list(reader)
            if any(None in row or None in row.values() for row in rows):
                raise ValueError("Each CSV row must have the same width as the header.")
        return source, rows, fields, None
    try:
        results = load_results_object(str(file_path), sync_coop=False)
    except Exception as exc:
        raise ValueError(f"Cannot load Results from {file_path}: {exc}") from exc
    if results.survey is not None:
        source["survey_digest"] = source_digest(results.survey)
    if against:
        reference = _load_survey(against, preview=True)
        if results.survey is None or _survey_differences(reference, results.survey):
            raise ValueError(
                "Recorded survey missing or different from --against. Run ep results check-survey."
            )
        source["verified_against"] = source_digest(reference)
    return (
        source,
        [row.get("answer") or {} for row in results],
        list(recorded_questions(results)),
        results,
    )


def _elapsed(row, name):
    from edsl.results.exposure_order import _start_instant, recorded_exposure

    event = recorded_exposure(row, name)
    start = _start_instant(event["started_at"])
    end = _start_instant(
        (row.get("raw_model_response") or {}).get(f"{name}_answered_at")
    )
    if start and end and event["presented"] is not False:
        seconds = (
            (end[0] - start[0]).total_seconds()
            + float("0." + end[1])
            - float("0." + start[1])
        )
        if seconds >= 0:
            return seconds


def _item(name, rows, results, question):
    from edsl.results.completion_summary import _answer_present
    from edsl.results.scale_diagnostics import number
    from .results_outcomes import _outcome

    values = [r[name] for r in rows if _answer_present(r.get(name))]
    counts = Counter(json.dumps(v, sort_keys=True) for v in values)
    n = len(values)
    item = {
        "question": name,
        "answered": n,
        "missing": len(rows) - n,
        "missing_rate": (len(rows) - n) / len(rows) if rows else None,
        "distinct": len(counts),
        "entropy_bits": (
            -sum(c / n * math.log2(c / n) for c in counts.values()) if n else None
        ),
    }
    if results is not None:
        item["outcomes"] = dict(
            Counter(_outcome(row, name)["status"] for row in results)
        )
        seconds = [s for row in results if (s := _elapsed(row, name)) is not None]
        if seconds:
            item["timing"] = {
                "n": len(seconds),
                "median_seconds": statistics.median(seconds),
            }
    options = getattr(question, "question_options", None)
    kind = getattr(question, "question_type", None)
    if isinstance(options, list) and kind in (
        "linear_scale",
        "multiple_choice",
        "yes_no",
        "dropdown",
        "likert_five",
    ):

        def option_key(value):
            if kind == "linear_scale" and number(value) is not None:
                return number(value)
            if getattr(question, "use_code", False):
                return str(value)
            return json.dumps(value, sort_keys=True)

        # Count a selection once per interview. Entropy above uses whole answers.
        selections = Counter()
        for value in values:
            choices = (
                value if kind == "dropdown" and isinstance(value, list) else [value]
            )
            selections.update({option_key(choice) for choice in choices})
        item["option_counts"] = [
            {"option": v, "count": selections[option_key(v)]} for v in options
        ]
    numeric = list(map(number, values))
    if n and None not in numeric:
        item.update(
            mean=statistics.mean(numeric),
            sd=statistics.stdev(numeric) if n > 1 else None,
        )
        low, high = number(getattr(question, "min_value", None)), number(
            getattr(question, "max_value", None)
        )
        if kind == "linear_scale" and isinstance(options, list) and options:
            endpoints = list(map(number, options))
            if None not in endpoints:
                low, high = min(endpoints), max(endpoints)
        if low is not None or high is not None:
            item.update(
                floor_rate=numeric.count(low) / n if low is not None else None,
                ceiling_rate=numeric.count(high) / n if high is not None else None,
                outside_bounds=sum(
                    (low is not None and x < low) or (high is not None and x > high)
                    for x in numeric
                ),
            )
    return item


@click.command()
@_source_options
@click.option(
    "--question",
    multiple=True,
    help="Select question names or CSV columns. Repeatable.",
)
def diagnostics(file_path, against, source_type, question):
    """Report item missingness, variation, recorded timing and outcomes for one Results or CSV file.

    Missingness includes every blank across all rows, including skips.
    """
    try:
        source, rows, fields, results = _read(file_path, against, source_type)
        if set(question) - set(fields):
            raise ValueError(
                "Unknown questions. Use stored answer names or exact CSV headers."
            )
        questions = (
            results.survey.question_names_to_questions()
            if results is not None and results.survey is not None
            else {}
        )
        items = [
            _item(name, rows, results, questions.get(name))
            for name in question or fields
        ]
        output({"source": source, "row_count": len(rows), "items": items})
    except (
        ValueError,
        TypeError,
        KeyError,
        OSError,
        csv.Error,
        ArithmeticError,
    ) as exc:
        error("INVALID_DIAGNOSTICS", str(exc), exit_code=EXIT_VALIDATION)


@click.command()
@_source_options
@click.option(
    "--definition",
    required=True,
    help='Scale JSON or file, e.g. {"items":["a","b"],"reverse_scored":["b"],"range":[1,5]}',
)
@click.option(
    "--min-n", type=click.IntRange(min=1), help="Check minimum complete rows."
)
@click.option(
    "--min-alpha",
    type=click.FloatRange(max=1),
    help="Check minimum raw Cronbach alpha for this scale only.",
)
def scale(file_path, against, source_type, definition, min_n, min_alpha):
    """Assess complete-case scale reliability on one Results or CSV file.

    Optional NumPy enables eigenvalues and one-factor omega. A threshold
    check is descriptive and cannot establish validity.
    """
    from edsl.results.scale_diagnostics import scale_diagnostics

    try:
        source, rows, fields, _ = _read(file_path, against, source_type)
        report = scale_diagnostics(rows, load_json_object(definition), fields)
        report["source"] = source
        warnings = []
        if "instrument_revision" in report["definition"]:
            warnings.append(
                {
                    "code": "DECLARED_REVISION",
                    "message": "The revision label is metadata. Verify its mapping to the recorded survey digest.",
                }
            )
        if report["n"] < max(20, 5 * len(report["definition"]["items"])):
            warnings.append(
                {
                    "code": "SMALL_SAMPLE",
                    "message": "Few complete rows. Reliability estimates may be unstable.",
                }
            )
        if report["mcdonald_omega"] is None:
            warnings.append(
                {
                    "code": "OMEGA_UNAVAILABLE",
                    "reason": report["dimensionality"]["status"],
                }
            )
        if min_alpha is not None and not math.isfinite(min_alpha):
            raise ValueError("Choose a finite --min-alpha.")
        checks = {}
        if min_n is not None:
            checks["min_n"] = {"minimum": min_n, "met": report["n"] >= min_n}
        if min_alpha is not None:
            alpha = report["cronbach_alpha"]
            checks["min_alpha"] = {
                "minimum": min_alpha,
                "met": alpha is not None and alpha >= min_alpha,
            }
        json.dumps(report, allow_nan=False)
        if checks:
            report["checks"] = checks
            if not all(check["met"] for check in checks.values()):
                error(
                    "SCALE_CRITERIA_UNMET",
                    "Scale criteria unmet or undefined for this source.",
                    details=[report],
                    exit_code=EXIT_VALIDATION,
                )
        output(report, warnings=warnings)
    except (
        ValueError,
        TypeError,
        KeyError,
        OSError,
        csv.Error,
        ArithmeticError,
    ) as exc:
        error("INVALID_SCALE", str(exc), exit_code=EXIT_VALIDATION)
