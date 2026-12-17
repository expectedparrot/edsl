"""Validate exported percentage grids before using their individual completion counters."""

from itertools import product
from math import ceil, isclose, isfinite, prod
import re

from .logic import _numbered


def _percentage(test):
    value = test.get("Conjuction", test.get("Conjunction"))
    if (
        isinstance(value, str) and re.fullmatch(r"[0-9]{1,3}(?:[.][0-9]+)?%", value)
        and test.get("Conjunction", value) == value and float(value[:-1]) <= 100
    ):
        return float(value[:-1]) / 100


def _interval(qid, terms):
    """A percentage on the lower bound and AND on the upper form one coordinate."""
    if len(terms) != 2 or (share := _percentage(terms[0])) is None:
        return None
    locator = f"q://{qid}/ChoiceTextEntryValue"
    for term, op in zip(terms, ("GreaterThanOrEqual", "LessThanOrEqual")):
        if (
            term.get("Type") != "Expression" or term.get("LogicType") != "Question"
            or term.get("QuestionID") != qid or term.get("QuestionIDFromLocator", qid) != qid
            or term.get("QuestionIsInLoop", "no") != "no" or term.get("Operator") != op
            or term.get("ChoiceLocator") != locator or term.get("LeftOperand", locator) != locator
            or not isinstance(term.get("RightOperand"), str)
            or not re.fullmatch(r"-?(0|[1-9][0-9]{0,8})", term["RightOperand"])
            or term.keys() - {
                "Type", "LogicType", "Operator", "QuestionID", "QuestionIDFromLocator",
                "QuestionIsInLoop", "ChoiceLocator", "LeftOperand", "RightOperand", "Description",
                "Conjuction", "Conjunction",
            }
        ):
            return None
    upper = terms[1]
    if (
        upper.get("Conjuction", upper.get("Conjunction")) != "And"
        or upper.get("Conjunction", "And") != "And"
        or int(terms[0]["RightOperand"]) > int(upper["RightOperand"])
    ):
        return None
    return [(tuple(terms), share)]


def _axis(compiler, logic):
    if not isinstance(logic, dict) or set(logic) != {"0", "Type"} or logic["Type"] != "BooleanExpression":
        return None
    group = logic["0"]
    terms = _numbered(group, {"Type"})
    if not terms or group.get("Type") != "If":
        return None
    qid = terms[0].get("QuestionID")
    if not isinstance(qid, str) or compiler.question_placements.get(qid) != 1:
        return None
    source = compiler.raw.get(qid, {})
    if (source.get("QuestionType") == "TE" and source.get("Selector") == "SL"
            and not source.get("DisplayLogic") and not source.get("InPageDisplayLogic")):
        return _interval(qid, terms)
    options = source.get("Choices")
    if (
        source.get("QuestionType") != "MC"
        or source.get("Selector") not in ("SAVR", "SAHR", "SACOL", "DL", "SB")
        or not isinstance(options, dict)
        or any(source.get(key) for key in (
            "DynamicChoices", "DynamicChoicesData", "DisplayLogic", "InPageDisplayLogic"
        ))
    ):
        return None
    available = {f"q://{qid}/SelectableChoice/{key}" for key in options}
    axis = []
    for test in terms:
        locator = test.get("ChoiceLocator")
        share = _percentage(test)
        if (
            test.get("Type") != "Expression" or test.get("LogicType") != "Question"
            or test.get("Operator") != "Selected" or test.get("QuestionID") != qid
            or test.get("QuestionIDFromLocator", qid) != qid
            or test.get("QuestionIsInLoop", "no") != "no"
            or not isinstance(locator, str) or locator not in available
            or test.get("LeftOperand", locator) != locator
            or share is None
            or test.keys() - {
                "Type", "LogicType", "Operator", "QuestionID", "QuestionIDFromLocator",
                "QuestionIsInLoop", "ChoiceLocator", "LeftOperand", "Description",
                "Conjuction", "Conjunction",
            }
        ):
            return None
        available.remove(locator)
        axis.append(((test,), share))
    return axis


def cross_counters(compiler, definitions):
    """Keep the exported list index (SubQuotaID) distinct from the grid coordinate."""
    expanded = {}
    for key, parent in definitions.items():
        if ":" in key or parent["Occurrences"] > 2**53 - 1:
            return None
        if parent["LogicType"] == "Simple":
            expanded[key] = parent
            continue
        cells = parent["CrossLogicDef"]
        axes = [_axis(compiler, logic) for logic in parent["Logic"]]
        if (
            len(axes) < 2 or not all(axes)
            or len({group["0"]["0"]["QuestionID"] for group in parent["Logic"]}) != len(axes)
            or prod(map(len, axes)) != len(cells)
        ):
            return None
        for index, coordinates in enumerate(product(*(range(len(axis)) for axis in axes))):
            cell = cells[index]
            cell_id = "X".join(map(str, coordinates))
            if (
                not isinstance(cell, dict) or cell.get("ID") != cell_id
                or cell.keys() - {"ID", "Description", "Logic", "Occurrences", "OverrideOccurrences"}
            ):
                return None
            # Percentages occupy the conjunction slot on the source axes.
            # Only strip them after proving the cell is that exact conjunction.
            expected = {"Type": "BooleanExpression"}
            condition = {"Type": "BooleanExpression"}
            amount = parent["Occurrences"]
            for i, coordinate in enumerate(coordinates):
                terms, share = axes[i][coordinate]
                amount *= share
                kind = "AndIf" if i else "If"
                group = {"Type": kind, **{str(j): t for j, t in enumerate(terms)}}
                expected[str(i)] = group
                bare = {k: v for k, v in terms[0].items() if k not in ("Conjuction", "Conjunction")}
                condition[str(i)] = {**group, "0": bare}
            limit = cell.get("Occurrences")
            automatic = parent["QuotaAction"] == "EndCurrentSurvey"
            # Only an explicit, matching override can replace the percentage.
            explicit = "OverrideOccurrences" in cell
            if explicit and (
                type(cell["OverrideOccurrences"]) is not int or cell["OverrideOccurrences"] != limit
            ):
                return None
            if (
                cell.get("Logic") != expected or type(limit) not in (int, float)
                or not 0 <= limit <= parent["Occurrences"] or not isfinite(limit)
                or not (explicit or isclose(limit, amount, rel_tol=1e-12))
            ):
                return None
            # The integer count reaches the exported threshold at ceil(limit).
            # Never redistribute fractional remainders across cells.
            name = f"{key}:{index}"
            cross = dict(quota_id=key, subquota_id=str(index), cell_id=cell_id, source_occurrences=limit)
            if explicit:
                cross.update(percentage_target=amount, override_occurrences=cell["OverrideOccurrences"])
            expanded[name] = dict(
                ID=name, QuotaAction=parent["QuotaAction"], LogicType="Simple",
                Occurrences=ceil(limit), Logic=condition, cross=cross,
            )
            if automatic:
                for option in ("EndSurveyOptions", "OverQuotaAction"):
                    if option in parent:
                        expanded[name][option] = parent[option]
    return expanded
