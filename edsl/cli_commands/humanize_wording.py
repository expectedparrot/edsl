"""Compare local human survey wording with approved respondent examples."""

import csv
import json
from pathlib import Path
from typing import Any

import click
from pydantic import BaseModel, ConfigDict, Field

from edsl.cli_shared import EXIT_USAGE, EXIT_VALIDATION, error, private_output
from .humanize_interviews import describe_survey_context


class WordingCase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    answers: dict[str, Any] = Field(default_factory=dict)
    expected: dict[str, str] = Field(min_length=1)


class WordingSuite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cases: list[WordingCase] = Field(min_length=1)


def check_wording(survey, schema, cases, csv_path, source_paths):
    inline = isinstance(cases, WordingSuite)
    if inline:
        suite = cases
    else:
        source_paths = [*source_paths, cases]
        suite = WordingSuite.model_validate(json.loads(cases.read_text(encoding="utf-8-sig")))
    if csv_path:
        destination = csv_path.resolve()
        for source in map(Path, source_paths):
            if (source.resolve() in destination.parents
                    or (destination.exists() and destination.samefile(source))):
                error("USAGE_ERROR", "Choose a CSV destination separate from the inputs.",
                      exit_code=EXIT_USAGE)

    seen = set()
    rows = []
    for case in suite.cases:
        if not case.name.strip() or case.name in seen:
            raise ValueError(f"Expected distinct nonblank case names; got {case.name!r}.")
        seen.add(case.name)
        unknown = case.expected.keys() - set(survey.question_names)
        if unknown:
            raise ValueError(f"Unknown wording targets in case {case.name!r}: {sorted(unknown)}.")
        try:
            context, _ = describe_survey_context(survey, schema, case.answers)
        except ValueError as exc:
            raise ValueError(f"Case {case.name!r}: {exc}") from exc
        for question, expected in case.expected.items():
            actual = context["rendered_question_texts"][question]
            rows.append({"case": case.name, "question": question,
                         "expected": expected, "actual": actual, "matches": expected == actual})

    failures = [row for row in rows if not row["matches"]]
    report = {"cases": len(seen), "checked": len(rows), "mismatches": len(failures)}
    if csv_path:
        with private_output(csv_path) as tmp, tmp.open("w", encoding="utf-8", newline="") as out:
            writer = csv.DictWriter(out, fieldnames=["case", "question", "expected", "actual", "matches"])
            writer.writeheader()
            writer.writerows(rows)
        report["csv"] = str(csv_path)
    if failures:
        error(
            "WORDING_MISMATCH",
            f"{len(failures)} of {len(rows)} wording checks differ from the approved text.",
            suggestion="Compare expected and actual text in the failing cases. For a complete CSV, use ep surveys check-wording with --output.",
            details=[{**report, "examples": failures[:10]}],
            exit_code=EXIT_VALIDATION,
        )
    if inline:
        report["comparisons"] = rows
    return report


@click.command("check-wording", short_help="Verify exact web survey wording for example respondents.")
@click.argument("survey_path", type=click.Path(exists=True))
@click.option("--schema", "schema_path", type=click.Path(exists=True, dir_okay=False),
              help="Use settings from this browser schema. Defaults to local survey wording without overrides.")
@click.option("--cases", type=click.Path(exists=True, dir_okay=False, path_type=Path),
              help="JSON with a cases list. Each case supplies name, answers, and expected question wording.")
@click.option("--answers", help="One sample answer history as an inline JSON object, for use with --expect.")
@click.option("--expect", multiple=True, nargs=2, metavar="QUESTION TEXT",
              help="Check this question against exact respondent wording. Repeat for several questions.")
@click.option("--output", "-o", type=click.Path(dir_okay=False, path_type=Path),
              help="Write all comparisons to CSV, including failures.")
def check_web_wording(survey_path, schema_path, cases, answers, expect, output):
    """Check respondent-facing question text before publishing a web survey.

    For a single check, no cases file is needed:

    \b
    ep surveys check-wording intake.ep --answers '{"channel":"Phone"}' --expect next "When should we call?"

    For a suite, a case may contain:

    \b
    {"name":"phone","answers":{"channel":"Phone"},"expected":{"next":"When should we call?"}}

    The local renderer uses earlier answers to resolve the question text.
    The check exits with code 5 if any expected wording differs.
    """
    from .humanize import validate_local_schema

    if cases is not None and (answers is not None or expect):
        error("USAGE_ERROR", "Choose either --cases or inline --expect checks.", exit_code=EXIT_USAGE)
    if cases is None:
        if not expect or len(dict(expect)) != len(expect):
            error("USAGE_ERROR", "Supply --cases FILE or --expect QUESTION TEXT once per target.", exit_code=EXIT_USAGE)
        try:
            samples = json.loads(answers) if answers is not None else {}
        except ValueError:
            error("INVALID_JSON", "--answers requires a JSON object of earlier answers.", exit_code=EXIT_USAGE)
        if not isinstance(samples, dict):
            error("USAGE_ERROR", "--answers requires a JSON object.", exit_code=EXIT_USAGE)
        cases = WordingSuite(cases=[WordingCase(name="inline", answers=samples, expected=dict(expect))])
    validate_local_schema(survey_path, schema_path, wording_cases=cases, wording_csv=output)
