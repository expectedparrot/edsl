"""Check the rendered text of saved survey questions for sample respondents."""

import csv
import json
from pathlib import Path
from typing import Annotated, Any, Literal

import click
from pydantic import BaseModel, ConfigDict, Field

from edsl.cli_shared import (
    EXIT_ERROR,
    EXIT_USAGE,
    EXIT_VALIDATION,
    error,
    output,
    private_output,
    read_json_file,
)
from .job_prompt_preview import prompt_text_mismatches
from .survey_question_model import preview

Text = Annotated[str, Field(min_length=1)]


class PromptCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: Text
    scope: Literal["either", "user", "system"] = "either"
    expect_text: list[Text] = Field(default_factory=list)
    forbid_text: list[Text] = Field(default_factory=list)


class PromptCase(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Text
    answers: dict[str, Any] = Field(default_factory=dict)
    traits: dict[str, Any] = Field(default_factory=dict)
    scenario: dict[str, Any] = Field(default_factory=dict)
    checks: list[PromptCheck] = Field(min_length=1)


class PromptSuite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cases: list[PromptCase] = Field(min_length=1)


def _validate_cases(cases, positions):
    names = set()
    for case in cases:
        if case.name in names:
            raise ValueError(f"Duplicate case name {case.name!r}.")
        names.add(case.name)
        unknown = case.answers.keys() - positions.keys()
        if unknown:
            raise ValueError(
                f"Unknown answer names in {case.name!r}: {sorted(unknown)}."
            )
        for check in case.checks:
            if check.question not in positions:
                raise ValueError(
                    f"Unknown question {check.question!r} in {case.name!r}."
                )
            if not check.expect_text and not check.forbid_text:
                raise ValueError(
                    f"Supply expect_text or forbid_text for {case.name!r}, question {check.question!r}."
                )


def _run_checks(survey, cases, positions):
    records = []
    for case in cases:
        rendered = {}
        for check in case.checks:
            record = {
                "case": case.name,
                "question": check.question,
                "scope": check.scope,
            }
            try:
                if check.question not in rendered:
                    prior_answers = {
                        name: value
                        for name, value in case.answers.items()
                        if positions[name] < positions[check.question]
                    }
                    rendered[check.question] = preview(
                        survey,
                        check.question,
                        prior_answers,
                        case.traits,
                        case.scenario,
                    )
                prompts = rendered[check.question]
                if prompts["unprovided_prior_answers"]:
                    record["unprovided_prior_answers"] = prompts[
                        "unprovided_prior_answers"
                    ]
                missing, found = prompt_text_mismatches(
                    prompts, check.expect_text, check.forbid_text, check.scope
                )
                record.update(
                    passed=not (missing or found),
                    missing_text=missing,
                    forbidden_text_found=found,
                )
            except Exception as exc:
                record.update(passed=False, render_error=str(exc))
            records.append(record)
    return records


_DEFAULT_COLUMNS = ("case", "question", "scope", "passed")
_REPORT_FIELDS = (
    *_DEFAULT_COLUMNS,
    "result",
    "missing_text",
    "forbidden_text_found",
    "unprovided_prior_answers",
    "render_error",
)


def _report_columns(specs):
    columns = {}
    for spec in specs or _DEFAULT_COLUMNS:
        field, sep, heading = spec.partition("=")
        heading = heading if sep else field
        if field not in _REPORT_FIELDS or not heading.strip() or heading in columns:
            raise ValueError(
                f"Invalid column {spec!r}. Use a field from {', '.join(_REPORT_FIELDS)} and unique nonempty headings."
            )
        columns[heading] = field
    return columns


def _write_report(report, records, columns):
    with private_output(report) as temp, temp.open(
        "w", encoding="utf-8", newline=""
    ) as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        for record in records:
            values = {**record, "result": "pass" if record["passed"] else "fail"}
            row = {}
            for heading, field in columns.items():
                value = values.get(field, "")
                row[heading] = (
                    json.dumps(value, ensure_ascii=False)
                    if isinstance(value, list)
                    else value
                )
            writer.writerow(row)


@click.command(
    "check-prompts",
    short_help="Check simulated model prompts, memory and answer piping.",
)
@click.argument("survey_path", type=click.Path(exists=True, dir_okay=False))
@click.option(
    "--cases",
    required=True,
    metavar="FILE",
    help="JSON file of named prompt cases, or '-' for stdin.",
)
@click.option(
    "--rows",
    type=click.Path(exists=True, path_type=Path),
    help='Expand the case templates once per CSV, JSON or ScenarioList .ep row. Use {"$field":"column"} for a value.',
)
@click.option(
    "--output",
    "-o",
    "report",
    type=click.Path(dir_okay=False, path_type=Path),
    help="Save a CSV with every verdict, including failed checks.",
)
@click.option(
    "--column",
    "column_specs",
    multiple=True,
    metavar="FIELD[=HEADING]",
    help="Select CSV fields in order or rename them, e.g. --column case=visit_id --column question --column result. result is pass/fail; passed is boolean.",
)
def check_prompts(survey_path, cases, rows, report, column_specs):
    """Render selected questions locally and check literal text, without inference.

    For exact question text shown in a web survey, use ep surveys check-wording.

    Each case supplies a name, optional answers, traits and scenario, and one
    or more checks. Put prior responses in answers under saved question names
    and stimulus variables in scenario. A check names a question and lists expect_text and/or
    forbid_text strings. Scope is either (default), user or system.
    A full answer history is allowed. Only answers preceding each question in
    the saved survey order are supplied. This checks wording independently
    of whether the interview routes to that question.

    Example cases file:

    \b
    {"cases":[{"name":"visit","answers":{"first":"bright"},
      "checks":[{"question":"closing","expect_text":["bright"]}]}]}

    ep surveys check-prompts survey.ep --cases visits.json --output report.csv

    For a changing table, put {"$field":"visit_id"} in the case name and
    {"$field":"source column"} wherever a case needs a value.
    ep surveys check-prompts survey.ep --cases template.json --rows visits.csv -o report.csv
    """
    from .surveys import _load_survey

    if column_specs and not report:
        error("USAGE_ERROR", "--column requires a CSV --output.", exit_code=EXIT_USAGE)
    try:
        columns = _report_columns(column_specs)
    except ValueError as exc:
        error("USAGE_ERROR", str(exc), exit_code=EXIT_USAGE)
    if report and (
        report.suffix.lower() != ".csv"
        or report.resolve() in {Path(survey_path).resolve(), Path(cases).resolve()}
        or (
            rows
            and (
                report.resolve() == rows.resolve()
                or rows.resolve() in report.resolve().parents
            )
        )
    ):
        error(
            "USAGE_ERROR", "Choose a separate .csv report file.", exit_code=EXIT_USAGE
        )
    try:
        survey = _load_survey(survey_path, preview=True)
    except Exception as exc:
        error("INVALID_SURVEY", str(exc), exit_code=EXIT_VALIDATION)
    positions = {name: index for index, name in enumerate(survey.question_names)}
    try:
        document = read_json_file(cases)
        if rows:
            from .prompt_case_rows import expand_prompt_cases

            document = expand_prompt_cases(document, rows)
        suite = PromptSuite.model_validate(document)
        _validate_cases(suite.cases, positions)
    except (ValueError, OSError, csv.Error) as exc:
        error("INVALID_PROMPT_CASES", str(exc), exit_code=EXIT_USAGE)

    records = _run_checks(survey, suite.cases, positions)
    if report:
        try:
            _write_report(report, records, columns)
        except OSError as exc:
            error("IO_ERROR", str(exc), exit_code=EXIT_ERROR)
    input_hint = (
        "Some referenced prior questions have no sample answer. Check unprovided_prior_answers, "
        "then supply those values in the case's answers under the survey question names if the respondent answered them. "
        "Scenario fields describe the stimulus."
    )
    incomplete = any(row.get("unprovided_prior_answers") for row in records)
    failed = sum(not row["passed"] for row in records)
    if failed:
        hint = (
            input_hint
            if incomplete
            else "Inspect missing or forbidden text and render errors in details. Use ep surveys preview-prompt to read one full prompt."
        )
        error(
            "PROMPT_TEXT_MISMATCH",
            f"{failed} of {len(records)} prompt checks failed.",
            suggestion=hint,
            details=records,
            exit_code=EXIT_VALIDATION,
        )
    data = {"checks": records}
    if report:
        data["saved"] = {"path": str(report)}
    output(data, warnings=[input_hint] if incomplete else [])
