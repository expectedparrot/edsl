"""Finite arithmetic for conditional embedded data. Never evaluate QSF expressions."""

import json
import re
from decimal import Decimal

from .scoring import _category_terms, _FIELD, _SCORE, arithmetic_field


_NUMBER = re.compile(r"-?(?:0|[1-9][0-9]{0,11})(?:\.[0-9]{1,4})?")
_LIMIT = 256
_MAX_PAIRS = 1024


def formula(value):
    """Recognize a category score, scaled score or addition to an earlier field."""
    score = _SCORE.fullmatch(value)
    if score:
        return "score", score[1], 1
    if not (value.startswith("$e{") and value.endswith("}")):
        return None
    body = value[3:-1]
    if body.count("*") == 1:
        left, right = map(str.strip, body.split("*"))
        for source, factor in ((left, right), (right, left)):
            score = _SCORE.fullmatch(source)
            if score and re.fullmatch(r"[1-9][0-9]{0,3}", factor):
                return "score", score[1], int(factor)
    if body.count("+") == 1:
        left, right = map(str.strip, body.split("+"))
        field = arithmetic_field(left)
        if field and (_NUMBER.fullmatch(right) or arithmetic_field(right)):
            return "add", field[1], right
    return None


def _scaled_score(category, factor, compiler):
    domains = []
    terms = _category_terms(
        category, compiler.raw, compiler.earlier_answers | compiler.optional_score_answers,
        compiler.question_placements, compiler.referenced, domains=domains,
    )
    if not terms:
        return None
    totals = {0}
    for weights in domains:
        if len(weights) > _LIMIT:
            return None
        totals = {old + w for old in totals for w in weights}
        if len(totals) > _LIMIT:
            return None
    expression = "([" + ", ".join(terms) + f"] | sum) * {factor}"
    return expression, {str(n * factor) for n in totals}


def _addition(left, right):
    name, values = left
    other, increments = right
    if len(values) * len(increments) > _MAX_PAIRS:
        return None
    # Emit exact decimal strings. Only closed numeric codes enter the lookup,
    # so the delimiter cannot occur in either operand. Missing inputs stay blank.
    lookup = {}
    for value in sorted(values - {""}):
        for step in sorted(increments - {""}):
            total = Decimal(value) + Decimal(step)
            key = value + "|" + step if other else value
            lookup[key] = format(total.normalize(), "f") if total else "0"
    if not lookup:
        return None
    operand = name + ".answer"
    if other:
        operand += f" ~ '|' ~ {other}.answer"
    domain = set(lookup.values())
    if "" in values or "" in increments:
        domain.add("")
    if len(domain) > _LIMIT:
        return None
    return f"{json.dumps(lookup)}.get({operand}, '')", domain


def compile_calculations(compiler, values, outputs):
    """Resolve operands at branch entry. Keep unrelated text pipes on their own path."""
    calculated, inputs = {}, {}
    # Reading the old value before or at its own write is unambiguous.
    # After a sibling write the operand could mean its old or new value.
    written = set(outputs) - values.keys()

    def source(key):
        if key in written or key not in compiler.fields:
            return None
        name, domain = compiler.fields[key]
        if (
            not domain or compiler.guaranteed_field_domains.get(key) != domain
            or any(v and not _NUMBER.fullmatch(v) for v in domain)
        ):
            return None
        inputs[key] = name
        return name, domain

    for key, value in values.items():
        operation = formula(value)
        if not operation:
            # A later sum may depend on a copy of the previous round's total.
            alias = _FIELD.fullmatch(value)
            if alias and (prior := source(alias[1])):
                calculated[key] = prior[0] + ".answer", prior[1].copy()
            written.add(key)
            continue
        kind, first, second = operation
        if kind == "score":
            result = _scaled_score(first, second, compiler)
        else:
            left = source(first)
            field = arithmetic_field(second)
            right = source(field[1]) if field else (None, {second})
            result = left and right and _addition(left, right)
        if not result:
            return None
        calculated[key] = result
        written.add(key)
    return calculated, inputs


def grouped_row_count(compiler, group):
    """Fold a sequence of pure increments when no step observes an intermediate value."""
    from .treatment import initial_literals

    if (
        group.type != "group" or group.raw.keys() - {"Type", "FlowID", "Description", "Flow"}
        or not 2 <= len(group.children) < _LIMIT
    ):
        return None
    field = None
    checks = []
    for branch in group.children:
        if (
            branch.type != "branch" or len(branch.children) != 1
            or branch.raw.keys() - {"Type", "FlowID", "Description", "BranchLogic", "Flow"}
        ):
            return None
        logic = branch.branch_logic
        if not isinstance(logic, dict):
            return None
        test = logic.get("0", {})
        test = test.get("0") if isinstance(test, dict) else None
        if (
            not isinstance(test, dict)
            or logic != {"Type": "BooleanExpression", "0": {"Type": "If", "0": test}}
            or test.get("Type") != "Expression" or test.get("LogicType") != "Question"
            or test.get("Operator") != "EqualTo" or not compiler.numeric_row_locator(test)
            or not isinstance(test.get("RightOperand"), str)
            or not _NUMBER.fullmatch(test["RightOperand"])
        ):
            return None
        qid = test["QuestionID"]
        evidence = compiler.flow_exposures.get(qid)
        if (
            not evidence or evidence[0] or qid not in compiler.exposure_blocks
            or compiler.question_placements[qid] != 1 or compiler.referenced[qid] != 1
        ):
            return None
        item = compiler.numeric_row_item(test, evidence[1])
        if item is None:
            return None
        child, = branch.children
        values = initial_literals(child, branch=True, calculations=True)
        if (
            not values or len(child.raw["EmbeddedData"]) != 1
            or not compiler.supports_positioned_literal(child)
        ):
            return None
        key, value = next(iter(values.items()))
        if (
            (field is not None and key != field) or key not in compiler.conditional_fields
            or formula(value) != ("add", key, "1")
        ):
            return None
        field = key
        checks.append(dict(
            branch_flow_id=branch.id, flow_id=child.id, qid=qid,
            row=test["ChoiceLocator"].rsplit("/", 1)[1],
            question=item.question_name, value=test["RightOperand"],
        ))

    previous, domain = compiler.fields.get(field, (None, None))
    if (
        not domain or compiler.guaranteed_field_domains.get(field) != domain
        or any(not re.fullmatch(r"0|[1-9][0-9]{0,10}", v) for v in domain)
    ):
        return None
    totals = {str(int(v) + i) for v in domain for i in range(len(checks) + 1)}
    if len(totals) > _LIMIT:
        return None
    # The imported question names and validated decimals are the only
    # values put into this template. Missing optional answers contribute zero.
    parts = [
        f"1 if {c['question']} is defined and {c['question']}.answer == {c['value']} else 0"
        for c in checks
    ]
    expression = f"({previous}.answer | int) + ([" + ", ".join(parts) + "] | sum)"
    return field, previous, expression, totals, checks
