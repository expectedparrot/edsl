"""Check proposed structured answers against a saved survey's response models."""

import json

import click
from pydantic import ValidationError

from edsl.cli_shared import EXIT_USAGE, EXIT_VALIDATION, error, output, read_json_file
from edsl.questions.exceptions import QuestionAnswerValidationError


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
def check_answers(survey_path, cases, inline_cases):
    """Test the saved structured response model for each named question locally.

    Each case has question and answer, with optional case_id and expected
    ("accept" or "reject"). Omit expected to observe the actual behavior.
    All expectations are checked in one invocation. A mismatch exits 5 and
    error.details contains the full set of observations.

    This checks JSON answers against the saved field constraints, before
    provider reply repair or translation. It does not simulate an interview.

    \b
    ep surveys check-answers survey.ep --case '{"question":"rating","answer":0,"expected":"accept"}'
    ep surveys check-answers survey.ep --cases checks.json
    """
    from .surveys import _load_survey

    if bool(cases) == bool(inline_cases):
        error(
            "USAGE_ERROR",
            "Supply either --cases FILE or one or more --case values.",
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
                check.update(
                    observed="reject", reason=str(getattr(exc, "message", exc))
                )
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
        failures = sum(check.get("passed") is False for check in checks)
        if failures:
            error(
                "VALIDATION_ERROR",
                f"{failures} of {len(checks)} answer cases disagreed with expectations.",
                suggestion="Compare expected and observed in details, then review the saved question's constraints.",
                details=checks,
                exit_code=EXIT_VALIDATION,
            )
        output({"checks": checks})
    except Exception as exc:
        error(
            "ANSWER_CHECK_ERROR",
            str(exc),
            suggestion="Check that the saved question defines a structured response model.",
            exit_code=EXIT_VALIDATION,
        )
