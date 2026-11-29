"""Compare local human survey wording with approved respondent examples."""

import csv
import json
from pathlib import Path
from typing import Any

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


def check_wording(survey, schema, cases_path, csv_path, source_paths):
    if csv_path:
        destination = csv_path.resolve()
        for source in [cases_path, *map(Path, source_paths)]:
            if (source.resolve() in destination.parents
                    or (destination.exists() and destination.samefile(source))):
                error("USAGE_ERROR", "Choose a CSV destination separate from the inputs.",
                      exit_code=EXIT_USAGE)

    suite = WordingSuite.model_validate(json.loads(cases_path.read_text(encoding="utf-8-sig")))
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
            suggestion="Compare expected and actual text for the failing cases. Use --wording-csv for every comparison.",
            details=[{**report, "examples": failures[:10]}],
            exit_code=EXIT_VALIDATION,
        )
    return report
