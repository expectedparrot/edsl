"""Validate exported percentage grids before using their individual completion counters."""

from itertools import product
from math import ceil, isclose, isfinite, prod
import re

from .logic import _numbered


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
        percent = test.get("Conjuction", test.get("Conjunction"))
        if (
            test.get("Type") != "Expression" or test.get("LogicType") != "Question"
            or test.get("Operator") != "Selected" or test.get("QuestionID") != qid
            or test.get("QuestionIDFromLocator", qid) != qid
            or test.get("QuestionIsInLoop", "no") != "no"
            or not isinstance(locator, str) or locator not in available
            or test.get("LeftOperand", locator) != locator
            or not isinstance(percent, str) or not re.fullmatch(r"[0-9]{1,3}(?:\.[0-9]+)?%", percent)
            or test.get("Conjunction", percent) != percent
            or float(percent[:-1]) > 100
            or test.keys() - {
                "Type", "LogicType", "Operator", "QuestionID", "QuestionIDFromLocator",
                "QuestionIsInLoop", "ChoiceLocator", "LeftOperand", "Description",
                "Conjuction", "Conjunction",
            }
        ):
            return None
        available.remove(locator)
        axis.append((test, float(percent[:-1]) / 100))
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
            or len({axis[0][0]["QuestionID"] for axis in axes}) != len(axes)
            or prod(map(len, axes)) != len(cells)
        ):
            return None
        for index, coordinates in enumerate(product(*(range(len(axis)) for axis in axes))):
            cell = cells[index]
            cell_id = "X".join(map(str, coordinates))
            if (
                not isinstance(cell, dict) or cell.get("ID") != cell_id
                or cell.keys() - {"ID", "Description", "Logic", "Occurrences"}
            ):
                return None
            # Percentages occupy the conjunction slot on the source axes.
            # Only strip them after proving the cell is that exact conjunction.
            expected = {"Type": "BooleanExpression"}
            condition = {"Type": "BooleanExpression"}
            amount = parent["Occurrences"]
            for i, coordinate in enumerate(coordinates):
                term, share = axes[i][coordinate]
                amount *= share
                kind = "AndIf" if i else "If"
                expected[str(i)] = {"Type": kind, "0": term}
                bare = {k: v for k, v in term.items() if k not in ("Conjuction", "Conjunction")}
                condition[str(i)] = {"Type": kind, "0": bare}
            limit = cell.get("Occurrences")
            if (
                cell.get("Logic") != expected or type(limit) not in (int, float)
                or not 0 <= limit <= parent["Occurrences"] or not isfinite(limit)
                or not isclose(limit, amount, rel_tol=1e-12)
            ):
                return None
            # The integer count reaches the exported threshold at ceil(limit).
            # Never redistribute fractional remainders across cells.
            name = f"{key}:{index}"
            expanded[name] = dict(
                ID=name, QuotaAction="ForBranching", LogicType="Simple",
                Occurrences=ceil(limit), Logic=condition,
                cross=dict(quota_id=key, subquota_id=str(index), cell_id=cell_id,
                           source_occurrences=limit),
            )
    return expanded
