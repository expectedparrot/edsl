"""Prove that every counter in a fresh quota group must stay at zero."""

import re

from .logic import boolean_expression


def _absent_question(test, placements):
    qid = test.get("QuestionID")
    if (
        test.get("LogicType") != "Question" or test.get("Type") != "Expression"
        or not isinstance(qid, str) or not qid or placements.get(qid)
        or test.get("QuestionIDFromLocator", qid) != qid
        or test.get("QuestionIsInLoop") not in (None, "no")
    ):
        return None
    locator = test.get("ChoiceLocator")
    if not isinstance(locator, str):
        return None
    left = test.get("LeftOperand", locator)
    if test.get("Operator") == "Displayed":
        if locator == f"q://{qid}/DisplayableQuestion/1" and left in (locator, f"q://{qid}/QuestionDisplayed"):
            return qid
    elif (
        test.get("Operator") in ("GreaterThan", "GreaterThanOrEqual")
        and locator == left == f"q://{qid}/ChoiceTextEntryValue"
        and isinstance(test.get("RightOperand"), str)
        and re.fullmatch(r"[1-9][0-9]{0,8}", test["RightOperand"])
    ):
        # An unsubmitted entry cannot reach a strictly positive lower bound.
        return qid
    elif (
        test.get("Operator") == "Selected" and left == locator
        and re.fullmatch(rf"q://{re.escape(qid)}/(?:SelectableChoice|SelectableAnswer)/[0-9]+", locator)
    ):
        return qid
    return None


def _cross_inactive(data, placements, absent):
    """Percentage weights do not matter if every cell needs an unplaced choice."""
    dimensions = data.get("Logic")
    cells = data.get("CrossLogicDef")
    if not all(isinstance(rows, list) and rows for rows in (dimensions, cells)):
        return False
    for cell in cells:
        if (
            not isinstance(cell, dict) or cell.get("Count", 0) != 0
            or type(cell.get("Occurrences")) not in (int, float) or not cell["Occurrences"] > 0
        ):
            return False
    for logic in [*dimensions, *(cell.get("Logic") for cell in cells)]:
        if not isinstance(logic, dict) or logic.get("Type") != "BooleanExpression":
            return False
        groups = [v for k, v in logic.items() if k != "Type"]
        if not groups:
            return False
        for group in groups:
            if not isinstance(group, dict) or group.get("Type") not in ("If", "AndIf"):
                return False
            tests = [v for k, v in group.items() if k != "Type"]
            if not tests:
                return False
            for test in tests:
                if not isinstance(test, dict) or test.get("Operator") != "Selected":
                    return False
                qid = _absent_question(test, placements)
                if not qid:
                    return False
                absent.add(qid)
    return True


def _proof(data, placements, proven):
    absent, dependencies = set(), set()

    def impossible(test):
        qid = _absent_question(test, placements)
        if qid:
            absent.add(qid)
            return True
        key = test.get("QuotaID")
        if (
            test.get("Type") == "Expression" and test.get("LogicType") == "Quota"
            and test.get("Operator") == "QuotaMet" and test.get("QuotaType", "Simple") == "Simple"
            and isinstance(key, str) and key in proven
            and test.get("LeftOperand") == f"qo://{key}/QuotaMet"
        ):
            dependencies.add(key)
            return True
        return False

    def combine(op, values):
        # One impossible conjunct rules out a match. Every disjunct must fail.
        return any(values) if op == "and" else all(values)

    if data.get("LogicType") == "Simple":
        if not boolean_expression(data.get("Logic"), impossible, combine):
            return None
    elif data.get("LogicType") != "Cross" or not _cross_inactive(data, placements, absent):
        return None
    return dict(quota_id=data["ID"], action=data["QuotaAction"], limit=data["Occurrences"],
                unplaced_qids=sorted(absent), unmet_quota_ids=sorted(dependencies))


def unplaced_counters(compiler, definitions):
    """Partition an independently validated PlaceInAll group without guessing missing answers."""
    if not compiler.closed_inventory:
        return []
    inactive = []
    for data in definitions.values():
        if data.get("Count", 0) != 0:
            continue
        # A zero limit is already full. Only an unobserved automatic
        # action can be elided, and only if a match is impossible.
        if data["Occurrences"] == 0 and data["QuotaAction"] != "EndCurrentSurvey":
            continue
        proof = _proof(data, compiler.question_placements, {})
        if proof:
            inactive.append(proof)
    return inactive


def inactive_quotas(compiler):
    """Require a closed proof for the whole inventory, regardless of source order."""
    if compiler.scripted:
        return []
    pending = {}
    groups = []
    grouped = False
    for element in compiler.source.metadata["qsf_misc_elements"]:
        kind = element.get("Element")
        if kind in ("QT", "Quota", "Quotas"):
            return []
        if kind not in ("QG", "QO"):
            continue
        data = element.get("Payload")
        if not isinstance(data, dict):
            return []
        if kind == "QG":
            grouped = True
            if (data.get("MultipleMatch") != "PlaceInAll" or data.get("Public", False) is not False
                    or not isinstance(data.get("Quotas"), list)):
                return []
            groups.extend(data["Quotas"])
            continue
        key = data.get("ID")
        if (
            not isinstance(key, str) or not key or key in pending or element.get("PrimaryAttribute") != key
            or data.get("QuotaAction") not in ("ForBranching", "DontDisplayBlock", "DontDisplaySurvey")
            or data.get("QuotaRealm", "Survey") != "Survey" or data.get("QuotaSchedule") is not None
            or type(data.get("Occurrences")) is not int or data["Occurrences"] <= 0
            or data.get("Count", 0) != 0
        ):
            return []
        pending[key] = data
    if grouped and (not all(isinstance(k, str) for k in groups)
                   or len(groups) != len(pending) or set(groups) != set(pending)):
        return []
    proven = {}
    while pending:
        before = len(pending)
        for key, data in list(pending.items()):
            evidence = _proof(data, compiler.question_placements, proven)
            if evidence:
                proven[key] = evidence
                del pending[key]
        if len(pending) == before:
            return []
    return list(proven.values())
