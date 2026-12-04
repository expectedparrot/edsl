"""Replay brief-derived expectations against a local Survey's routing rules."""

import json
from itertools import combinations, permutations, product
from math import comb, factorial, prod
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from edsl.cli_shared import EXIT_USAGE, EXIT_VALIDATION, error, output
from edsl.surveys.base import EndOfSurvey
from edsl.surveys.block_order import arrange
from edsl.surveys.ordered_route import OrderedRoute

# A case that leaves the order open is checked in every permitted order, up to
# this many. Past it, the case must name the order it is about.
MAX_ROUTES = 24


class PathCase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    expected_path: list[str]
    answers: dict[str, Any] = Field(default_factory=dict)
    scenario: dict[str, Any] = Field(default_factory=dict)
    agent: dict[str, Any] = Field(default_factory=dict)
    block_order: list[str] | None = None
    question_order: list[str] | None = None
    sampled_questions: list[str] | None = None


class PathSuite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cases: list[PathCase] = Field(min_length=1)


class _WrittenRoute:
    """The survey's own navigation, for a survey asked in written order."""

    def __init__(self, survey):
        self.survey = survey

    def _name(self, question):
        return None if question == EndOfSurvey else question.question_name

    def first(self, context):
        question = self.survey.next_question()
        if (
            question != EndOfSurvey
            and self.survey.rule_collection.skip_question_before_running(0, context)
        ):
            question = self.survey.next_question(question, context)
        return self._name(question)

    def next(self, current, context):
        return self._name(self.survey.next_question(current, context))


class _CaseError(ValueError):
    def __init__(self, message, suggestion):
        super().__init__(message)
        self.suggestion = suggestion


def _routes(survey, case):
    """Each order or sample the case is checked in: (labels, OrderedRoute).

    A case can fix the block order, the full question order, or the sample.
    Whatever it leaves open is checked in every permitted way, up to
    MAX_ROUTES; past that the case must say which one it means.
    """
    plan = survey.question_order
    names = survey.question_names
    policy = plan.get("block_order")
    sampling = survey.question_sampling
    shuffled_blocks = [b for b in plan["blocks"] if b["method"] == "permute"]
    allowed = policy.get("allowed_orders") if policy else None
    members_of = {block["name"]: block["questions"] for block in plan["blocks"]}

    def check_block_order(block_order):
        if not policy:
            raise _CaseError(
                f"Case {case.name!r} gives block_order, but the survey doesn't move whole blocks.",
                "Remove block_order from the case.",
            )
        if sorted(block_order) != sorted(policy["blocks"]):
            raise _CaseError(
                f"Case {case.name!r} has block_order {block_order}; it must list each of "
                f"{policy['blocks']} once.",
                "Name every block exactly once.",
            )
        if allowed is not None and list(block_order) not in allowed:
            raise _CaseError(
                f"Case {case.name!r} has block_order {block_order}, which the survey's "
                "allowed_orders don't include.",
                f"Use one of {allowed}.",
            )

    if case.question_order is not None:
        order = list(case.question_order)
        if sorted(order) != sorted(names):
            raise _CaseError(
                f"Case {case.name!r}: question_order must list every question once.",
                "List each question in the order the respondent sees it.",
            )
        block_order = None
        if policy:
            block_order = sorted(
                policy["blocks"],
                key=lambda b: min(order.index(q) for q in members_of[b]),
            )
            check_block_order(block_order)
        shuffled = {
            b["name"]: [q for q in order if q in b["questions"]] for b in shuffled_blocks
        }
        if arrange(plan, names, shuffled, block_order) != order:
            raise _CaseError(
                f"Case {case.name!r}: question_order isn't an order this survey can produce.",
                "Keep fixed questions in place and blocks together.",
            )
        orders = [(block_order, shuffled)]
        order_count = 1
    else:
        if case.block_order is not None:
            check_block_order(case.block_order)
        if case.block_order is not None or not policy:
            block_count = 1
        else:
            block_count = len(allowed) if allowed is not None else factorial(len(policy["blocks"]))
        order_count = block_count * prod(
            factorial(len(b["questions"])) for b in shuffled_blocks
        )

    if case.sampled_questions is not None:
        if not sampling:
            raise _CaseError(
                f"Case {case.name!r} gives sampled_questions, but the survey doesn't sample.",
                "Remove sampled_questions from the case.",
            )
        picked = list(case.sampled_questions)
        eligible = sampling["eligible_questions"]
        if (
            len(set(picked)) != len(picked)
            or not set(picked) <= set(eligible)
            or len(picked) != sampling["sample_size"]
            or not set(sampling["required_questions"]) <= set(picked)
        ):
            raise _CaseError(
                f"Case {case.name!r} has sampled_questions {picked}; it must be "
                f"{sampling['sample_size']} of {eligible}, including "
                f"{sampling['required_questions']}.",
                "Name a sample the survey can draw.",
            )
        sample_count = 1
    elif sampling:
        required = list(sampling["required_questions"])
        optional = [q for q in sampling["eligible_questions"] if q not in required]
        extra = sampling["sample_size"] - len(required)
        sample_count = comb(len(optional), extra)
    else:
        sample_count = 1

    total = order_count * sample_count
    if total > MAX_ROUTES:
        missing = []
        if policy and case.block_order is None and case.question_order is None:
            missing.append(f'"block_order", e.g. {policy["blocks"]}')
        if shuffled_blocks and case.question_order is None:
            missing.append('"question_order", listing every question in order')
        if sampling and case.sampled_questions is None:
            missing.append(f'"sampled_questions", {sampling["sample_size"]} of {sampling["eligible_questions"]}')
        raise _CaseError(
            f"Case {case.name!r} doesn't say which order to check, and this survey "
            f"has {total} possible orders.",
            "Add " + " or ".join(missing) + ".",
        )

    if case.question_order is None:
        if case.block_order is not None:
            block_options = [list(case.block_order)]
        elif policy:
            block_options = (
                [list(o) for o in allowed]
                if allowed is not None
                else [list(o) for o in permutations(policy["blocks"])]
            )
        else:
            block_options = [None]
        shuffle_options = [
            [(b["name"], list(p)) for p in permutations(b["questions"])]
            for b in shuffled_blocks
        ]
        orders = [
            (block_order, dict(choice))
            for block_order in block_options
            for choice in product(*shuffle_options)
        ]
    if case.sampled_questions is not None:
        samples = [list(case.sampled_questions)]
    elif sampling:
        samples = [required + list(more) for more in combinations(optional, extra)]
    else:
        samples = [None]

    routes = []
    for block_order, shuffled in orders:
        order = arrange(plan, names, shuffled, block_order) if plan["blocks"] else names
        for sample in samples:
            labels = {}
            if policy:
                labels["block_order"] = block_order
            if shuffled_blocks or case.question_order is not None:
                labels["question_order"] = order
            unselected = ()
            if sample is not None:
                labels["sampled_questions"] = sample
                unselected = [q for q in sampling["eligible_questions"] if q not in sample]
            routes.append((labels, OrderedRoute(survey, order, unselected)))
    return routes


def _replay(survey, case, routing_inputs, route, labels=None):
    context = {f"scenario.{k}": v for k, v in case.scenario.items()}
    context.update({f"agent.{k}": v for k, v in case.agent.items()})
    visited = []
    record = {"name": case.name, "passed": False, "visited": visited, **(labels or {})}

    unknown = case.answers.keys() - set(survey.question_names) - set(case.expected_path)
    if unknown:
        return {
            **record,
            "message": f"Unknown answer keys: {', '.join(sorted(unknown))}.",
        }

    try:
        actual = route.first(context)

        # Compare the end as a final step; a matching prefix alone cannot pass.
        for expected in [*case.expected_path, None]:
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
            if actual is None:
                break
            if actual in case.answers:
                context[f"{actual}.answer"] = case.answers[actual]
            elif actual in routing_inputs:
                return {
                    **record,
                    "message": f"Supply an answer for routing input {actual!r}.",
                }
            actual = route.next(actual, context)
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

    names = survey.question_names
    routing_inputs = {
        names[index]
        for rule in survey.rule_collection
        for index in rule.named_questions_by_index
    }

    if not (survey.question_order.get("blocks") or survey.question_sampling):
        written = _WrittenRoute(survey)
        checked = [
            _replay(survey, case, routing_inputs, written) for case in suite.cases
        ]
    else:
        try:
            routes = [_routes(survey, case) for case in suite.cases]
        except _CaseError as exc:
            error("INVALID_PATH_CASES", str(exc), exc.suggestion, EXIT_USAGE)
        checked = []
        for case, case_routes in zip(suite.cases, routes):
            # The case must hold in every order it covers; report the first
            # order where it doesn't.
            replays = [
                _replay(survey, case, routing_inputs, route, labels)
                for labels, route in case_routes
            ]
            failed = [replay for replay in replays if not replay["passed"]]
            checked.append(failed[0] if failed else replays[0])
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
