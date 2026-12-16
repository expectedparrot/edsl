"""Compile conditional rank options from earlier matrix and ranking answers."""

import re
from dataclasses import replace

from ...surveys.in_page_conditions import literal
from .logic import boolean_expression
from .piping import matrix_sources
from .questions import display
from .rankings import PipedRankColumns


def _tests(logic, allowed):
    """Accept a conjunction only when all the required predicates occur once."""
    def term(test):
        qid = test.get("QuestionID")
        path = test.get("ChoiceLocator")
        if (
            test.get("LogicType") != "Question" or test.get("QuestionIsInLoop") not in (None, "no")
            or test.get("QuestionIDFromLocator", qid) != qid or not isinstance(path, str)
            or test.get("LeftOperand", path) != path
        ):
            return None
        for key, (source, suffix, op, threshold) in allowed.items():
            if (
                source == qid and path == f"q://{source}/{suffix}"
                and test.get("Operator") == op and test.get("RightOperand") == threshold
            ):
                return key
        return None

    result = boolean_expression(logic, term, lambda op, parts: " ".join(parts) if op == "and" else None)
    return bool(result and sorted(result.split()) == sorted(allowed))


def _candidate(compiler, row, previous):
    match = re.fullmatch(
        r"\$\{q://([^/{}]+)/ChoiceGroup/(SelectedChoicesForAnswer/([0-9]+)|ChoiceWithLowestValue)\}",
        str(row.get("Display")),
    )
    if not match:
        return None
    source, _, column = match.groups()
    ranked = column is None
    if ranked:
        record = previous.get(source)
        carried = record and record.get("carried_matrix_rows")
        if (
            not carried or not carried["selected"] or len(record["edsl_names"]) != 1
            or not compiler.questions[source].validation
            or not compiler.questions[source].validation.force_response
        ):
            return None
        matrix, column = carried["source_id"], carried["answer_id"]
        name, = record["edsl_names"]
        if name not in compiler.rankings or compiler.rankings[name].count is not None:
            return None
    else:
        matrix = source
    if matrix not in compiler.earlier_answers or matrix not in previous:
        return None
    parent, items = compiler.earlier_answers[matrix]
    if len(items) != 1 or items[0].question_type != "matrix" or items[0].allow_partial:
        return None
    selection = matrix_sources(parent, items, compiler.raw[matrix]).get(
        (matrix, "ChoiceGroup/SelectedChoicesForAnswer", column)
    )
    if not selection:
        return None
    count = (matrix, "SelectedAnswerCount/" + column, "GreaterThan" if ranked else "EqualTo", "1")
    if ranked and not _tests(compiler.raw[source].get("DisplayLogic"), {"count": count}):
        return None
    # An omitted alternative is identified by source row ID, never by
    # display position. A carried rank uses the extra x prefix.
    logic = row.get("DisplayLogic")
    excluded = None
    if not _tests(logic, {"count": count}):
        for choice, label in zip(parent.choices, selection.rows, strict=True):
            skip = (
                (source, "ChoiceNumericEntryValue/" + carried["rows"][choice.id], "NotEqualTo", "1")
                if ranked else (matrix, f"SelectableChoice/{choice.id}/{column}", "NotSelected", None)
            )
            if _tests(logic, {"count": count, "skip": skip}):
                excluded = label
                break
        else:
            return None

    options = selection.expression(as_list=True)
    ranking = f"({name}.answer if {name} is defined else none)" if ranked else "none"
    expression = options + f" | preferred_row({ranking}, {literal(excluded)}, {ranked!r})"
    return expression, (matrix, column, ranked), set(selection.rows) - {excluded}


def preference_ranking(compiler, question, raw, page_answers):
    """Rank fixed alternatives alongside sole selections and prior first choices."""
    if (
        raw.get("Selector") not in ("VR", "HR", "DND") or raw.get("SubSelector") != "TX"
        or not question.validation or question.validation.type != "Consecutive"
        or not question.validation.force_response or not isinstance(raw.get("Choices"), dict)
        or not isinstance(raw.get("ChoiceOrder"), list)
        or any(raw.get(k) for k in (
            "ChoiceDisplayLogic", "DynamicChoices", "DynamicChoicesData", "RecodeValues",
            "Randomization", "ChoiceRandomization", "Language", "GradingData", "DefaultChoices",
        ))
    ):
        return None
    ids = [c.id for c in question.choices]
    if (
        ids != list(map(str, raw["ChoiceOrder"])) or len(ids) != len(set(ids))
        or set(ids) != set(raw["Choices"])
    ):
        return None
    previous = {
        r["qid"]: r for r in compiler.crosswalk
        if r["qid"] not in page_answers and compiler.question_placements[r["qid"]] == 1
    }
    expressions, fixed, banks = {}, {}, {}
    for cid in ids:
        row = raw["Choices"][cid]
        if (
            not isinstance(row, dict) or row.keys() - {"Display", "DisplayLogic"}
            or not isinstance(row.get("Display"), str)
        ):
            return None
        text = display(row.get("Display"))
        if not row.get("DisplayLogic"):
            if not text or re.search(r"[{}<>]", row["Display"]) or text in fixed.values():
                return None
            fixed[cid] = text
            expressions[cid] = literal(text)
            continue
        candidate = _candidate(compiler, row, previous)
        if candidate is None:
            return None
        expression, key, labels = candidate
        if key in banks or any(
            other[:2] != key[:2] and values & labels for other, values in banks.items()
        ):
            return None
        banks[key] = labels
        expressions[cid] = expression
    # Fixed choices guarantee a nonempty ranking when no selection qualifies.
    if not fixed or not banks or any(set(fixed.values()) & labels for labels in banks.values()):
        return None
    choices = [replace(c, text="choice_" + c.id) for c in question.choices]
    local = dict(raw, Choices={c.id: {"Display": c.text} for c in choices})
    mapping = PipedRankColumns({cid: fixed.get(cid) for cid in ids}, None, expressions=expressions)
    return replace(question, choices=choices), local, mapping
