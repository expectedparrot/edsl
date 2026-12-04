"""Replay brief-derived expectations against a local Survey's routing rules."""

import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from edsl.cli_shared import EXIT_USAGE, EXIT_VALIDATION, error, output
from edsl.surveys.base import EndOfSurvey


class ShuffledStep(BaseModel):
    model_config = ConfigDict(extra="forbid")

    any_order: list[str] = Field(min_length=2)


class PathCase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    expected_path: list[str | ShuffledStep]
    answers: dict[str, Any] = Field(default_factory=dict)
    scenario: dict[str, Any] = Field(default_factory=dict)
    agent: dict[str, Any] = Field(default_factory=dict)


class PathSuite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cases: list[PathCase] = Field(min_length=1)


def _question_sequence(survey, answers, context, routing_inputs):
    """Ask the navigator for each reachable question using only answers seen so far."""
    question = survey.next_question(answers=context)
    while question != EndOfSurvey:
        name = question.question_name
        yield name
        if name in answers:
            context[f"{name}.answer"] = answers[name]
        elif name in routing_inputs:
            raise ValueError(f"Supply an answer for routing input {name!r}.")
        question = survey.next_question(question, context)


def _route_steps(survey, case, routing_inputs, blocks):
    context = {f"scenario.{k}": v for k, v in case.scenario.items()}
    context.update({f"agent.{k}": v for k, v in case.agent.items()})
    questions = _question_sequence(survey, case.answers, context, routing_inputs)
    for name in questions:
        members = blocks.get(name)
        if not members:
            yield name
            continue
        # Validated blocks can branch only at their exit. Check membership in
        # the navigator's declared order before reporting the unordered step.
        for expected in members[1:]:
            if next(questions, None) != expected:
                raise ValueError(
                    f"Routing left the shuffled block before reaching {expected!r}."
                )
        yield {"any_order": members}


def _replay(survey, case, routing_inputs, blocks):
    visited = []
    record = {"name": case.name, "passed": False, "visited": visited}
    expected_names = {
        name
        for step in case.expected_path
        for name in (step.any_order if isinstance(step, ShuffledStep) else [step])
    }
    unknown = case.answers.keys() - set(survey.question_names) - expected_names
    if unknown:
        return {
            **record,
            "message": f"Unknown answer keys: {', '.join(sorted(unknown))}.",
        }

    try:
        route = _route_steps(survey, case, routing_inputs, blocks)
        # Check the end as a final step so a matching prefix cannot pass.
        for step in [*case.expected_path, None]:
            actual = next(route, None)
            previous = visited[-1] if visited else None
            if actual is not None:
                visited.append(actual)
            expected = step
            if isinstance(step, ShuffledStep):
                expected = step.model_dump()
                if isinstance(actual, dict) and sorted(step.any_order) == sorted(
                    actual["any_order"]
                ):
                    continue
            if actual != expected:
                location = (
                    f"after {previous!r}" if previous is not None else "at the start"
                )
                message = f"{location}, expected {expected or 'end of survey'!r}, got {actual or 'end of survey'!r}."
                return {
                    **record,
                    "after": previous,
                    "expected": expected,
                    "actual": actual,
                    "message": message,
                }
    except Exception as exc:
        return {
            **record,
            "message": f"Could not evaluate routing after {visited}: {exc}",
        }
    return {**record, "passed": True}


def check_question_paths(survey, cases_path: Path):
    """Check every named case and emit the CLI's JSON result."""
    try:
        raw = json.loads(cases_path.read_text(encoding="utf-8"))
        suite = PathSuite.model_validate(raw)
    except ValidationError as exc:
        error(
            "INVALID_PATH_CASES",
            "Invalid question path cases.",
            "Check the cases file against the example in --help.",
            EXIT_USAGE,
            details=exc.errors(include_input=False, include_url=False),
        )
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        error(
            "INVALID_PATH_CASES",
            str(exc),
            "Provide a readable UTF-8 JSON file.",
            EXIT_USAGE,
        )

    if survey.question_sampling:
        error(
            "UNSUPPORTED_ROUTING",
            "This survey samples which questions are presented.",
            "Rehearse sampled questions with a test model and inspect the saved Results.",
            EXIT_USAGE,
        )

    names = survey.question_names
    routing_inputs = {
        names[index]
        for rule in survey.rule_collection
        for index in rule.named_questions_by_index
    }
    blocks = {
        b["questions"][0]: b["questions"] for b in survey.question_order["blocks"]
    }
    checked = [_replay(survey, case, routing_inputs, blocks) for case in suite.cases]
    failures = [case for case in checked if not case["passed"]]
    if failures:
        first = failures[0]
        error(
            "PATH_CHECK_FAILED",
            f"{len(failures)} of {len(checked)} cases failed. {first['name']}: {first['message']}",
            "Compare the saved rules with the expected paths, then rerun all cases.",
            EXIT_VALIDATION,
            details=failures,
        )
    output({"passed": len(checked), "cases": checked})
