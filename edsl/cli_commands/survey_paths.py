"""Replay brief-derived expectations against a local Survey's routing rules."""

import ast
import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from edsl.cli_shared import EXIT_USAGE, EXIT_VALIDATION, error, output
from edsl.surveys.base import EndOfSurvey


class PathCase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    expected_path: list[str]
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


def _routing_inputs(survey):
    names = survey.question_names
    return {names[i] for rule in survey.rule_collection for i in rule.named_questions_by_index}


def _replay(survey, case, routing_inputs):
    context = {f"scenario.{k}": v for k, v in case.scenario.items()}
    context.update({f"agent.{k}": v for k, v in case.agent.items()})
    visited = []
    record = {"name": case.name, "passed": False, "visited": visited}

    unknown = case.answers.keys() - set(survey.question_names) - set(case.expected_path)
    if unknown:
        return {
            **record,
            "message": f"Unknown answer keys: {', '.join(sorted(unknown))}.",
        }

    try:
        sequence = _question_sequence(survey, case.answers, context, routing_inputs)
        # Check the end as a final step. A matching prefix alone cannot pass.
        for expected in [*case.expected_path, None]:
            actual = next(sequence, None)
            previous = visited[-1] if visited else None
            if actual is not None:
                visited.append(actual)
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

    if survey.question_order.get("blocks") or survey.question_sampling:
        error(
            "UNSUPPORTED_ROUTING",
            "The survey assigns randomized question order or samples questions.",
            "Use check-paths for fixed-order, question-level routing.",
            EXIT_USAGE,
        )

    routing_inputs = _routing_inputs(survey)
    checked = [_replay(survey, case, routing_inputs) for case in suite.cases]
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


def question_routes(survey, definitions, *, known_names=None):
    """Trace named answer sheets in input order for a fixed questionnaire."""
    if survey.question_order.get("blocks") or survey.question_sampling:
        raise ValueError("Question-route rehearsal requires a fixed question order and selection.")
    if not definitions:
        raise ValueError("Provide at least one named set of sample answers.")
    from jinja2.meta import find_undeclared_variables
    from edsl.utilities.jinja import make_environment

    environment = make_environment()
    for rule in survey.rule_collection.non_default_rules:
        if any(isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
               and node.func.id in {"randint", "choice", "random", "uniform"}
               for node in ast.walk(rule.ast_tree)):
            raise ValueError("Sample answers do not determine a path through a randomized routing rule.")
        if "{{" in rule.expression and find_undeclared_variables(
            environment.parse(rule.expression)
        ) & {"scenario", "agent"}:
            raise ValueError("This rule needs scenario or agent context. Use check-paths --cases with those inputs.")

    names = set(survey.question_names) if known_names is None else known_names
    inputs = _routing_inputs(survey)
    paths = {}
    for label, answers in definitions.items():
        if not isinstance(answers, dict):
            raise ValueError(f"Route {label!r} must map question names to sample answers.")
        unknown = answers.keys() - names
        if unknown:
            raise ValueError(f"Route {label!r} has unknown answer keys: {', '.join(sorted(unknown))}.")
        try:
            paths[label] = list(_question_sequence(survey, answers, {}, inputs))
        except Exception as exc:
            raise ValueError(f"Route {label!r}: {exc}") from exc
    return paths
