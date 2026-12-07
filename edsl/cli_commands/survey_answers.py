"""Check proposed structured answers against a saved survey's response models."""

from collections import Counter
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
    "selection_count",
    "expected",
    "observed",
    "passed",
    "reason",
)


def _displayed_options_option(command):
    return click.option(
        "--displayed-options", type=click.Path(exists=True, dir_okay=False, path_type=Path),
        metavar="FILE", help="JSON mapping question names to the ordered options actually displayed in one interview.",
    )(command)


def _read_menus(path, survey):
    if path is None:
        return {}
    try:
        menus = read_json_file(str(path))
    except (OSError, UnicodeError) as exc:
        error("IO_ERROR", f"Cannot read displayed options: {exc}", exit_code=EXIT_ERROR)
    if not isinstance(menus, dict) or not all(isinstance(v, list) for v in menus.values()):
        error("USAGE_ERROR", "Expected a JSON object mapping question names to option arrays.", exit_code=EXIT_USAGE)
    unknown = menus.keys() - set(survey.question_names)
    if unknown:
        error("USAGE_ERROR", f"Unknown questions in --displayed-options: {sorted(unknown)}.", exit_code=EXIT_USAGE)
    return menus


def has_dynamic_options(question):
    from edsl.questions.question_base_gen_mixin import TemplateRenderer

    declared = getattr(question, "question_options", None)
    return isinstance(declared, (str, dict)) or (
        isinstance(declared, list) and any(TemplateRenderer.has_jinja_syntax(v) for v in declared)
    )


def menu_contract_guidance(path, questions):
    """Describe how to obtain raw reply schemas for a local saved survey."""
    from shlex import join

    dynamic = [q.question_name for q in questions if has_dynamic_options(q)]
    if not dynamic:
        return {}
    return {"raw_reply_schemas": {
        "questions_requiring_displayed_options": dynamic,
        "description": "Export one JSON Schema per selected question. Supply each interview's menu file to preserve the raw answer encoding, including numeric checkbox codes.",
        "command_template": join(["ep", "surveys", "response-schema", "--displayed-options",
                                  "MENUS.json", "-o", "CONTRACTS.json", "--", str(path)]),
        "selection": "Append the desired question names after the survey path, or omit them for all questions.",
    }}


def _response_model(question, menus):
    from edsl.questions.question_base import QuestionBase

    declared = getattr(question, "question_options", None)
    name = question.question_name
    dynamic = has_dynamic_options(question)
    if name not in menus:
        if dynamic:
            error(
                "DISPLAYED_OPTIONS_REQUIRED", f"Question {name!r} has interview-dependent options.",
                suggestion="Supply --displayed-options FILE with the ordered list actually shown, or select only fixed-menu questions.",
                details=[{"question": name, "question_options": declared}], exit_code=EXIT_VALIDATION,
            )
        return question.response_model

    menu = menus[name]
    if declared is None:
        error("USAGE_ERROR", f"Question {name!r} has no option list.", exit_code=EXIT_USAGE)
    if not dynamic:
        def counts(items):
            return Counter(json.dumps(v, sort_keys=True) for v in items)

        if counts(menu) - counts(declared):
            error("VALIDATION_ERROR", f"The displayed menu for {name!r} contains choices outside its saved options.", exit_code=EXIT_VALIDATION)
    spec = question.to_dict()
    spec["question_options"] = menu
    return QuestionBase.from_dict(spec).response_model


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
@_displayed_options_option
def check_answers(survey_path, cases, inline_cases, output_path, columns, displayed_options):
    """Test the saved structured response model for each named question locally.

    Each case has question and answer, with optional case_id and expected
    ("accept" or "reject"). Omit expected to observe the actual behavior.
    Use ep surveys response-schema to inspect the expected response shape.
    All expectations are checked in one invocation. A mismatch exits 5 and
    error.details contains the full set of observations.

    This checks raw answers before provider reply repair and interview answer
    translation. For a dynamic menu, pass --displayed-options FILE with the
    exact options shown in the interview being checked.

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
        if displayed_options:
            sources.append(displayed_options.resolve())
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
    except (OSError, UnicodeError) as exc:
        error("IO_ERROR", str(exc), exit_code=EXIT_ERROR)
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
        checks = _check_cases(survey, items, _read_menus(displayed_options, survey))
        if output_path:
            _write_report(output_path, columns, checks)
        failures = sum(check.get("passed") is False for check in checks)
        if failures:
            error(
                "VALIDATION_ERROR",
                f"{failures} of {len(checks)} answer cases disagreed with expectations.",
                suggestion="Compare expected and observed in details, then inspect the question with ep surveys response-schema.",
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


def _check_cases(survey, items, menus):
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

        saved = questions[question]
        if question not in models:
            models[question] = _response_model(saved, menus)
        check = {
            "case_id": case_id,
            "question": question,
            "question_type": saved.question_type,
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
        if saved.question_type == "checkbox" and isinstance(item["answer"], list):
            count = len(item["answer"])
            check["selection_count"] = count
            if check["observed"] == "accept" and saved.permissive:
                outside_min = saved.min_selections is not None and count < saved.min_selections
                outside_max = saved.max_selections is not None and count > saved.max_selections
                if outside_min or outside_max:
                    check["reason"] = (
                        f"The saved checkbox accepts {count} selections because permissive is true "
                        f"(min_selections={saved.min_selections}, max_selections={saved.max_selections}). "
                        "Set permissive to false on this question to enforce its configured limits."
                    )
        if "expected" in item:
            check.update(
                expected=item["expected"],
                passed=check["observed"] == item["expected"],
            )
        checks.append(check)
    return checks


@click.command(
    "response-schema",
    short_help="Inspect or export saved questions' JSON response schemas.",
)
@click.argument("survey_path", type=click.Path(exists=True))
@click.argument("question_names", nargs=-1)
@click.option(
    "--output",
    "-o",
    "output_path",
    type=click.Path(dir_okay=False, path_type=Path),
    help="Write a JSON object keyed by question name.",
)
@_displayed_options_option
def response_schema(survey_path, question_names, output_path, displayed_options):
    """Show JSON Schema for the structured response to each selected question.

    Supply question names in the desired order, or omit them for the whole
    survey. Each schema describes a response record with an answer field.
    Its local references resolve within that question's schema. Supply
    --displayed-options FILE for choices determined during the interview. Additional Python validators may enforce
    rules such as ordering and totals. Test actual values with check-answers.

    \b
    ep surveys response-schema survey.ep
    ep surveys response-schema survey.ep arrival forecast --output contracts.json
    """
    from pydantic.json_schema import GenerateJsonSchema
    from .surveys import _load_survey

    if output_path:
        target = output_path.resolve()
        source = Path(survey_path).resolve()
        if (
            (displayed_options is not None and target == displayed_options.resolve())
            or output_path.suffix.lower() != ".json"
            or target == source
            or source in target.parents
        ):
            error(
                "USAGE_ERROR",
                "Choose a separate .json output outside the survey and distinct from the displayed-options input.",
                exit_code=EXIT_USAGE,
            )
    try:
        survey = _load_survey(survey_path, preview=True)
    except Exception as exc:
        error(
            "INVALID_SURVEY",
            f"Could not load the saved survey: {exc}",
            exit_code=EXIT_VALIDATION,
        )
    questions = survey.question_names_to_questions()
    names = question_names or list(questions)
    missing = [name for name in names if name not in questions]
    if missing or len(names) != len(set(names)):
        error(
            "USAGE_ERROR",
            (
                f"Unknown questions: {', '.join(missing)}."
                if missing
                else "Supply each question name once."
            ),
            suggestion=f"Available questions: {', '.join(questions)}.",
            exit_code=EXIT_USAGE,
        )
    menus = _read_menus(displayed_options, survey)
    schemas = {}
    for name in names:
        try:
            schema = _response_model(questions[name], menus).model_json_schema(mode="validation")
            schema.setdefault("$schema", GenerateJsonSchema.schema_dialect)
            schemas[name] = schema
        except Exception as exc:
            error(
                "RESPONSE_SCHEMA_ERROR",
                f"Could not generate JSON Schema for question {name!r}: {exc}",
                suggestion="Select questions with a structured response model that supports JSON Schema.",
                exit_code=EXIT_VALIDATION,
            )
    if output_path:
        try:
            with private_output(output_path) as temp:
                temp.write_text(
                    json.dumps(schemas, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                )
        except OSError as exc:
            error("IO_ERROR", str(exc), exit_code=EXIT_ERROR)
        output({"saved": {"path": str(output_path), "question_names": list(schemas)}})
    else:
        output({"schemas": schemas})
