"""Self-comparisons over all submitted visits of one required text entry."""

from decimal import Decimal
import re

from .logic import boolean_expression


def any_visit_range(raw, block_id):
    """Report the source limits on the first submission for manual review.

    A valid first response witnesses every term forever. This reduction only
    holds for required entries visited unconditionally on every iteration.
    """
    if (
        raw.get("QuestionType") != "TE"
        or raw.get("Selector") != "SL"
        or any(raw.get(k) for k in ("DisplayLogic", "InPageDisplayLogic", "DefaultChoices", "Choices"))
    ):
        return None
    validation = raw.get("Validation")
    settings = validation.get("Settings") if isinstance(validation, dict) else None
    if (
        not isinstance(settings, dict)
        or settings.get("Type") != "CustomValidation"
        or settings.get("ForceResponse") != "ON"
        or settings.get("ForceResponseType", "ON") != "ON"
        or settings.keys() - {"Type", "ForceResponse", "ForceResponseType", "CustomValidation"}
    ):
        return None
    custom = settings.get("CustomValidation")
    if not isinstance(custom, dict) or custom.keys() - {"Logic", "Message"}:
        return None
    logic = custom.get("Logic")
    if not isinstance(logic, dict) or set(logic) - {"Type", "inPage", "0"}:
        return None
    qid = raw.get("QuestionID")
    locator = f"q://{qid}/ChoiceTextEntryValue"
    limits = {}

    def check(test):
        expected = dict(
            Type="Expression",
            LogicType="Question",
            QuestionID=qid,
            QuestionIsInLoop="yes",
            LoopAndMergeLoops=block_id + ",any",
            LoopTarget="evaluateAnyInArrayFunction",
            FunctionName="evaluateAnyInArrayFunction",
            ChoiceLocator=locator,
            LeftOperand=locator,
        )
        if not isinstance(test.get("Operator"), str):
            return None
        key = {
            "GreaterThan": "gt",
            "GreaterThanOrEqual": "gte",
            "LessThan": "lt",
            "LessThanOrEqual": "lte",
        }.get(test.get("Operator"))
        if (
            not key
            or key in limits
            or test.get("QuestionIDFromLocator", qid) != qid
            or test.get("Conjunction", test.get("Conjuction", "And")) != "And"
            or test.keys()
            - expected.keys()
            - {
                "Description",
                "Operator",
                "RightOperand",
                "QuestionIDFromLocator",
                "Conjuction",
                "Conjunction",
            }
            or any(test.get(k) != v for k, v in expected.items())
            or not isinstance(test.get("RightOperand"), str)
            or not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)", test["RightOperand"])
        ):
            return None
        limits[key] = test["RightOperand"]
        return "True"

    if not boolean_expression(logic, check) or not limits:
        return None
    if {"gt", "gte"} <= limits.keys() or {"lt", "lte"} <= limits.keys():
        return None
    low = limits.get("gt", limits.get("gte"))
    high = limits.get("lt", limits.get("lte"))
    if low is not None and high is not None:
        a, b = Decimal(low), Decimal(high)
        if a > b or (a == b and ("gt" in limits or "lt" in limits)):
            return None
    return limits
