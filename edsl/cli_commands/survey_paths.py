"""Replay brief-derived expectations against a local Survey's routing rules."""

import ast
import json
from itertools import combinations, permutations, product
from math import comb, factorial, perm, prod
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
    block_order: dict[str, list[str]] | list[str] | None = None
    question_order: list[str] | None = None
    sampled_questions: list[str] | None = None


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


class _WrittenRoute:
    """The survey's own navigation, for a survey asked in written order."""

    def __init__(self, survey):
        self.survey = survey

    def _name(self, question):
        return None if question == EndOfSurvey else question.question_name

    def first(self, context):
        return self._name(self.survey.next_question(answers=context))

    def next(self, current, context):
        return self._name(self.survey.next_question(current, context))


class _CaseError(ValueError):
    def __init__(self, message, suggestion):
        super().__init__(message)
        self.suggestion = suggestion


def _routes(survey, case):
    """Each order or sample the case is checked in: (labels, OrderedRoute).

    A case can fix the block orders, the full question order, or the sample.
    Whatever it leaves open is checked in every permitted way, up to
    MAX_ROUTES; past that the case must say which one it means.
    """
    plan = survey.question_order
    names = survey.question_names
    policies = {policy["name"]: policy for policy in plan.get("block_order", [])}
    sampling = survey.question_sampling
    # Followers derive their slots from a leader, including for explicit path checks.
    shuffled_blocks = [
        b for b in plan["blocks"] if b["method"] == "permute" and "follow_order_of" not in b
    ]
    members_of = {block["name"]: block["questions"] for block in plan["blocks"]}

    def check_sequence(order_name, sequence):
        policy = policies[order_name]
        size = policy.get("sample_size", len(policy["blocks"]))
        if (
            len(sequence) != size
            or len(set(sequence)) != size
            or not set(sequence) <= set(policy["blocks"])
        ):
            raise _CaseError(
                f"Case {case.name!r} has {order_name} order {sequence}; it must list "
                f"{size} distinct blocks from {policy['blocks']}.",
                "List the blocks this respondent sees, in presentation order.",
            )
        allowed = policy["allowed_orders"]
        if allowed is not None and list(sequence) not in allowed:
            raise _CaseError(
                f"Case {case.name!r} has {order_name} order {sequence}, which the "
                "survey's allowed_orders don't include.",
                f"Use one of {allowed}.",
            )

    named = {}
    if case.block_order is not None:
        if not policies:
            raise _CaseError(
                f"Case {case.name!r} gives block_order, but the survey doesn't move whole blocks.",
                "Remove block_order from the case.",
            )
        if isinstance(case.block_order, list):
            if len(policies) > 1:
                raise _CaseError(
                    f"Case {case.name!r} gives block_order as a list, but the survey "
                    f"has {len(policies)} block orders.",
                    "Give block_order as a mapping of order name to blocks, for "
                    + ", ".join(policies)
                    + ".",
                )
            named = {next(iter(policies)): list(case.block_order)}
        else:
            unknown = [n for n in case.block_order if n not in policies]
            if unknown:
                raise _CaseError(
                    f"Case {case.name!r} names block order {unknown[0]!r}, which the "
                    "survey doesn't have.",
                    f"Use the survey's block orders: {', '.join(policies)}.",
                )
            named = {n: list(seq) for n, seq in case.block_order.items()}
        for order_name, sequence in named.items():
            check_sequence(order_name, sequence)

    # A fixed parent sample can remove a whole nested order. It then
    # contributes no permutations and should have no draw in the receipt.
    omitted = {
        question
        for key, sequence in named.items()
        for block in policies[key]["blocks"] if block not in sequence
        for question in members_of[block]
    }
    if omitted:
        for key, policy in list(policies.items()):
            if all(q in omitted for b in policy["blocks"] for q in members_of[b]):
                if key in named:
                    raise _CaseError(
                        f"Case {case.name!r} draws {key!r} inside an omitted block.",
                        "Remove the inner draw or include its parent in block_order.",
                    )
                del policies[key]
        shuffled_blocks = [b for b in shuffled_blocks if not omitted.issuperset(b["questions"])]

    if case.question_order is not None:
        order = list(case.question_order)
        samples_blocks = any("sample_size" in p for p in policies.values())
        if (
            len(set(order)) != len(order)
            or not set(order) <= set(names)
            or (not samples_blocks and sorted(order) != sorted(names))
        ):
            raise _CaseError(
                f"Case {case.name!r}: question_order must list every question once.",
                "List each question in the order the respondent sees it.",
            )
        drawn = {
            order_name: sorted(
                [b for b in policy["blocks"] if any(q in order for q in members_of[b])],
                key=lambda b: min(order.index(q) for q in members_of[b] if q in order),
            )
            for order_name, policy in policies.items()
        }
        for order_name, sequence in list(drawn.items()):
            if not sequence and samples_blocks and order_name not in named:
                # arrange() below still checks that the enclosing sample
                # actually removes these questions.
                del drawn[order_name]
                continue
            check_sequence(order_name, sequence)
            if order_name in named and named[order_name] != sequence:
                raise _CaseError(
                    f"Case {case.name!r}: block_order gives {order_name} as "
                    f"{named[order_name]}, but question_order puts its blocks in "
                    f"the order {sequence}.",
                    "Make them agree, or give only question_order.",
                )
        shuffled = {
            b["name"]: [q for q in order if q in b["questions"]] for b in shuffled_blocks
        }
        if arrange(plan, names, shuffled, drawn) != order:
            raise _CaseError(
                f"Case {case.name!r}: question_order isn't an order this survey can produce.",
                "Keep fixed questions in place and blocks together.",
            )
        orders = [(drawn, shuffled)]
        open_orders = []
        order_count = 1
    else:
        open_orders = [n for n in policies if n not in named]
        order_count = prod(
            (
                len(policies[n]["allowed_orders"])
                if policies[n]["allowed_orders"] is not None
                else perm(
                    len(policies[n]["blocks"]),
                    policies[n].get("sample_size", len(policies[n]["blocks"])),
                )
            )
            for n in open_orders
        ) * prod(factorial(len(b["questions"])) for b in shuffled_blocks)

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
        if open_orders:
            missing.append(
                '"block_order" for '
                + ", ".join(f"{n} (e.g. {policies[n]['blocks']})" for n in open_orders)
            )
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
        order_options = []
        for order_name, policy in policies.items():
            if order_name in named:
                sequences = [named[order_name]]
            elif policy["allowed_orders"] is not None:
                sequences = [list(o) for o in policy["allowed_orders"]]
            else:
                sequences = [
                    list(o)
                    for o in permutations(policy["blocks"], policy.get("sample_size"))
                ]
            order_options.append([(order_name, seq) for seq in sequences])
        shuffle_options = [
            [(b["name"], list(p)) for p in permutations(b["questions"])]
            for b in shuffled_blocks
        ]
        orders = [
            (dict(drawn), dict(choice))
            for drawn in product(*order_options)
            for choice in product(*shuffle_options)
        ]
    if case.sampled_questions is not None:
        samples = [list(case.sampled_questions)]
    elif sampling:
        samples = [required + list(more) for more in combinations(optional, extra)]
    else:
        samples = [None]

    routes = []
    for drawn, shuffled in orders:
        order = arrange(plan, names, shuffled, drawn) if plan["blocks"] else names
        for sample in samples:
            labels = {}
            if policies:
                labels["block_order"] = drawn
            if shuffled_blocks or case.question_order is not None:
                labels["question_order"] = order
            unselected = set(names) - set(order)
            if sample is not None:
                labels["sampled_questions"] = sample
                unselected.update(
                    q for q in sampling["eligible_questions"] if q not in sample
                )
            routes.append((labels, OrderedRoute(survey, order, unselected)))
    return routes


def _replay(survey, case, routing_inputs, route, labels=None):
    context = {f"scenario.{k}": v for k, v in case.scenario.items()}
    context.update({f"agent.{k}": v for k, v in case.agent.items()})
    visited = []
    record = {"name": case.name, "passed": False, "visited": visited, **(labels or {})}

    expected_names = {
        name for step in case.expected_path
        for name in (step.any_order if isinstance(step, ShuffledStep) else [step])
    }
    unknown = case.answers.keys() - set(survey.question_names) - expected_names
    if unknown:
        return {
            **record,
            "message": f"Unknown answer keys: {', '.join(sorted(unknown))}.",
        }

    def advance(current):
        if current in case.answers:
            context[f"{current}.answer"] = case.answers[current]
        elif current in routing_inputs:
            raise ValueError(f"Supply an answer for routing input {current!r}.")
        return route.next(current, context)

    try:
        actual = route.first(context)

        # Compare the end as a final step; a matching prefix alone cannot pass.
        for expected in [*case.expected_path, None]:
            previous = visited[-1] if visited else None
            if isinstance(expected, ShuffledStep):
                expected = expected.model_dump()
                members = next(
                    (b["questions"] for b in survey.question_order["blocks"]
                     if b["method"] == "permute" and actual in b["questions"]),
                    None,
                )
                if members:
                    seen = []
                    while actual in members and actual not in seen:
                        seen.append(actual)
                        actual = advance(actual)
                    if set(seen) == set(members):
                        visited.append({"any_order": members})
                        if sorted(members) == sorted(expected["any_order"]):
                            continue
                        actual = visited[-1]
                    else:
                        actual = seen
                        visited.extend(seen)
                elif actual is not None:
                    visited.append(actual)
            elif actual is not None:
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
            actual = advance(actual)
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

    routing_inputs = _routing_inputs(survey)

    if not (survey.question_order.get("blocks") or survey.question_sampling):
        # A case can't ask for an order or sample this survey doesn't draw;
        # checking it against the written order would hide that.
        try:
            for case in suite.cases:
                if (
                    case.block_order is not None
                    or case.question_order is not None
                    or case.sampled_questions is not None
                ):
                    _routes(survey, case)
        except _CaseError as exc:
            error("INVALID_PATH_CASES", str(exc), exc.suggestion, EXIT_USAGE)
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


def require_fixed_routing(survey, *, with_context=False):
    """Check that responses alone can determine a repeatable route."""
    from jinja2 import nodes
    from jinja2.meta import find_undeclared_variables
    from edsl.utilities.jinja import make_environment

    environment = make_environment()
    for rule in survey.rule_collection.non_default_rules:
        if any(isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
               and node.func.id in {"randint", "choice", "random", "uniform"}
               for node in ast.walk(rule.ast_tree)):
            raise ValueError("Sample answers do not determine a path through a randomized routing rule.")
        template = environment.parse(rule.expression)
        if any(node.name == "random" for node in template.find_all(nodes.Filter)):
            raise ValueError("Sample answers do not determine a path through a randomized routing rule.")
        if not with_context and find_undeclared_variables(template) & {"scenario", "agent"}:
            raise ValueError("This rule needs scenario or agent context. Use check-paths --cases with those inputs.")


def question_routes(survey, definitions, *, known_names=None):
    """Trace named answer sheets in input order for a fixed questionnaire."""
    if survey.question_order.get("blocks") or survey.question_sampling:
        raise ValueError("Question-route rehearsal requires a fixed question order and selection.")
    if not definitions:
        raise ValueError("Provide at least one named set of sample answers.")
    require_fixed_routing(survey)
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
