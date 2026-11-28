"""Check proposed structured answers against a saved survey's response models."""

import csv
import json
from pathlib import Path

import click
from pydantic import ValidationError

from edsl.cli_shared import (
    EXIT_ERROR,
    EXIT_USAGE,
    EXIT_VALIDATION,
    error,
    output,
    private_output,
    read_json_file,
)
from edsl.questions.exceptions import QuestionAnswerValidationError


_REPORT_COLUMNS = (
    "case_id",
    "question",
    "question_type",
    "expected",
    "observed",
    "passed",
    "reason",
)


def _write_report(path, columns, checks):
    fields = columns or ("case_id", "question", "expected", "observed")
    with private_output(path) as temp, temp.open(
        "w", newline="", encoding="utf-8"
    ) as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(checks)


@click.command(
    "check-answers",
    short_help="Test sample answers against saved question constraints.",
)
@click.argument("survey_path", type=click.Path(exists=True))
@click.option(
    "--cases",
    metavar="FILE",
    help="Read a JSON array of cases from a file, or '-' for stdin.",
)
@click.option(
    "--case",
    "inline_cases",
    multiple=True,
    help="One JSON case. Repeat to test more answers.",
)
@click.option(
    "--output",
    "-o",
    "output_path",
    type=click.Path(dir_okay=False, path_type=Path),
    help="Save observed decisions to CSV, including expectation mismatches.",
)
@click.option(
    "--column",
    "columns",
    multiple=True,
    type=click.Choice(_REPORT_COLUMNS),
    help="Select a CSV column. Repeat for each desired field in order.",
)
def check_answers(survey_path, cases, inline_cases, output_path, columns):
    """Test the saved structured response model for each named question locally.

    Each case has question and answer, with optional case_id and expected
    ("accept" or "reject"). Omit expected to observe the actual behavior.
    All expectations are checked in one invocation. A mismatch exits 5 and
    error.details contains the full set of observations.

    This checks JSON answers against the saved field constraints, before
    scenario rendering, provider reply repair, and interview answer translation.

    \b
    ep surveys check-answers survey.ep --case '{"question":"rating","answer":0,"expected":"accept"}'
    ep surveys check-answers survey.ep --cases checks.json --output audit.csv
    """
    from .surveys import _load_survey

    if bool(cases) == bool(inline_cases):
        error(
            "USAGE_ERROR",
            "Supply either --cases FILE or one or more --case values.",
            exit_code=EXIT_USAGE,
        )
    if columns and (output_path is None or len(set(columns)) != len(columns)):
        error(
            "USAGE_ERROR",
            "Use distinct --column names with --output.",
            exit_code=EXIT_USAGE,
        )
    if output_path:
        target = output_path.resolve()
        sources = [Path(survey_path).resolve()]
        if cases and cases != "-":
            sources.append(Path(cases).resolve())
        if output_path.suffix.lower() != ".csv" or any(
            path == target or path in target.parents for path in sources
        ):
            error(
                "USAGE_ERROR",
                "Choose a separate .csv report outside the input files.",
                exit_code=EXIT_USAGE,
            )
    try:
        items = (
            read_json_file(cases)
            if cases
            else [json.loads(raw) for raw in inline_cases]
        )
    except json.JSONDecodeError as exc:
        error("INVALID_JSON", str(exc), exit_code=EXIT_USAGE)
    if not isinstance(items, list) or not items:
        error(
            "USAGE_ERROR",
            "Provide a nonempty JSON array of answer cases.",
            exit_code=EXIT_USAGE,
        )

    try:
        survey = _load_survey(survey_path, preview=True)
        checks = _check_cases(survey, items)
        if output_path:
            _write_report(output_path, columns, checks)
        failures = sum(check.get("passed") is False for check in checks)
        if failures:
            error(
                "VALIDATION_ERROR",
                f"{failures} of {len(checks)} answer cases disagreed with expectations.",
                suggestion="Compare expected and observed in details, then review the saved question's constraints.",
                details=checks,
                exit_code=EXIT_VALIDATION,
            )
        data = {"checks": checks}
        if output_path:
            data["saved"] = {"path": str(output_path), "row_count": len(checks)}
        output(data)
    except OSError as exc:
        error("IO_ERROR", str(exc), exit_code=EXIT_ERROR)
    except Exception as exc:
        error(
            "ANSWER_CHECK_ERROR",
            str(exc),
            suggestion="Check that the saved question defines a structured response model.",
            exit_code=EXIT_VALIDATION,
        )


def _check_cases(survey, items):
    questions = survey.question_names_to_questions()
    models = {}
    checks = []
    ids = set()
    for number, item in enumerate(items, 1):
        if not isinstance(item, dict) or "answer" not in item:
            error(
                "USAGE_ERROR",
                f"Case {number} needs question and answer fields.",
                exit_code=EXIT_USAGE,
            )
        unknown = set(item) - {"case_id", "question", "answer", "expected"}
        if unknown:
            error(
                "USAGE_ERROR",
                f"Unknown fields in case {number}: {sorted(unknown)}.",
                exit_code=EXIT_USAGE,
            )
        case_id = item.get("case_id", str(number))
        question = item.get("question")
        if not isinstance(case_id, str) or not case_id or case_id in ids:
            error(
                "USAGE_ERROR",
                f"Case {number} needs a unique nonempty string case_id.",
                exit_code=EXIT_USAGE,
            )
        ids.add(case_id)
        if not isinstance(question, str) or question not in questions:
            error(
                "USAGE_ERROR",
                f"Case {case_id!r} names unknown question {question!r}.",
                suggestion=f"Available questions: {', '.join(questions)}.",
                exit_code=EXIT_USAGE,
            )
        if "expected" in item and item["expected"] not in ("accept", "reject"):
            error(
                "USAGE_ERROR",
                f"Use accept or reject for expected in case {case_id!r}.",
                exit_code=EXIT_USAGE,
            )

        if question not in models:
            models[question] = questions[question].response_model
        check = {
            "case_id": case_id,
            "question": question,
            "question_type": questions[question].question_type,
        }
        try:
            validated = models[question].model_validate({"answer": item["answer"]})
        except (ValidationError, QuestionAnswerValidationError) as exc:
            check.update(observed="reject", reason=str(getattr(exc, "message", exc)))
        else:
            check.update(
                observed="accept",
                normalized_answer=validated.model_dump(mode="json")["answer"],
            )
        if "expected" in item:
            check.update(
                expected=item["expected"],
                passed=check["observed"] == item["expected"],
            )
        checks.append(check)
    return checks
