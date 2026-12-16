"""Finite arithmetic for conditional embedded data. Never evaluate QSF expressions."""

import json
import re
from decimal import Decimal

from .scoring import _category_terms, _FIELD, _SCORE, arithmetic_field


_NUMBER = re.compile(r"-?(?:0|[1-9][0-9]{0,11})(?:\.[0-9]{1,4})?")
_LIMIT = 256
_MAX_PAIRS = 1024


def formula(value):
    """Recognize a category score, scaled score or arithmetic on earlier fields."""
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
    # Accept only a flat list of signed integer terms. No source expression
    # or field name is copied into a template.
    parts = re.split(r"([+-])", body)
    if 3 <= len(parts) <= 63:
        terms = []
        for sign, token in zip(["+"] + parts[1::2], parts[::2]):
            token = token.strip()
            field = arithmetic_field(token)
            slider = re.fullmatch(r"\$\{q://(QID[0-9]+)/ChoiceNumericEntryValue/([0-9]+)\}", token)
            if slider:
                operand = slider.groups()
            elif field:
                operand = field[1]
            elif re.fullmatch(r"0|[1-9][0-9]{0,11}", token):
                operand = int(token)
            else:
                return None
            terms.append((-1 if sign == "-" else 1, operand))
        if any(not isinstance(key, int) for _, key in terms):
            return "linear", terms, None
    return None


def _linear(terms, source):
    """Bound each partial sum without enumerating all answer combinations."""
    totals = {0}
    expressions, guards = [], []
    for sign, key in terms:
        if isinstance(key, int):
            values = {key}
            expressions.append(str(sign * key))
        else:
            operand = source(key)
            if not operand:
                return None
            name, domain = operand
            if any("." in value for value in domain):
                return None
            values = {int(value) for value in domain if value}
            if "" in domain:
                guards.append(f"{name}.answer != ''")
            expressions.append(f"{sign} * ({name}.answer | int)")
        if not values or len(totals) * len(values) > _MAX_PAIRS:
            return None
        totals = {n + sign * v for n in totals for v in values}
        if len(totals) > _LIMIT:
            return None
    expression = "([" + ", ".join(expressions) + "] | sum)"
    domain = {str(n) for n in totals}
    if guards:
        expression = f"({expression} if {' and '.join(guards)} else '')"
        domain.add("")
    return expression, domain


def _scaled_score(category, factor, compiler):
    domains = []
    terms = _category_terms(
        category, compiler.raw, compiler.earlier_answers | compiler.optional_score_answers,
        compiler.question_placements, compiler.referenced, domains=domains,
    )
    if not terms:
        return None
    totals = integer_totals(domains, factor)
    if not totals:
        return None
    expression = "([" + ", ".join(terms) + f"] | sum) * {factor}"
    return expression, totals


def integer_totals(domains, factor=1):
    """A bounded superset of the integer results, including skipped grades."""
    totals = {0}
    for weights in domains:
        if not weights or len(weights) > _LIMIT:
            return None
        totals = {old + w for old in totals for w in weights}
        if len(totals) > _LIMIT:
            return None
    return {str(n * factor) for n in totals}


# Recognize only the explicit range conversion. Parse constants separately
# so a field name, template or Python expression cannot enter the arithmetic.
_PRODUCT = r"[0-9]{1,6}(?:\s*\*\s*[0-9]{1,6})?"
_PERCENT = re.compile(
    r"\$e\{\s*round\s*\(\s*\(\s*" + _SCORE.pattern
    + r"\s*-\s*(" + _PRODUCT + r")\s*\)\s*/\s*"
    + r"\(\s*(" + _PRODUCT + r")\s*-\s*(" + _PRODUCT + r")\s*\)"
    + r"\s*\*\s*100\s*,\s*0\s*\)\s*\}"
)


def score_percentages(compiler, originals, replacements):
    """Prove the category and scale for two consecutive score declarations."""
    if not originals or not replacements or originals.keys() != replacements.keys():
        return None

    def product(token):
        factors = token.split("*")
        return int(factors[0]) * (int(factors[1]) if len(factors) == 2 else 1)

    initial, tables, bounds = {}, {}, {}
    for key, token in originals.items():
        match = _PERCENT.fullmatch(replacements[key])
        category = _SCORE.fullmatch(token)
        if not category or not match or match[1] != category[1]:
            return None
        low, high, baseline = map(product, match.groups()[1:])
        if low != baseline or low >= high:
            return None
        raw = _scaled_score(category[1], 1, compiler)
        if not raw:
            return None
        initial[key] = raw
        table = {}
        for code in sorted(raw[1]):
            # Round once, with half points away from zero. Avoid binary
            # floating point and preserve negative scores for partial answers.
            numerator = 100 * (int(code) - low)
            integer, remainder = divmod(abs(numerator), high - low)
            points = integer + int(2 * remainder >= high - low)
            table[code] = str(-points if numerator < 0 else points)
        tables[key] = table
        bounds[key] = [low, high]
    return initial, tables, bounds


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
    operand = f"({name}.answer | string)"
    if other:
        operand += f" ~ '|' ~ ({other}.answer | string)"
    domain = set(lookup.values())
    if "" in values or "" in increments:
        domain.add("")
    if len(domain) > _LIMIT:
        return None
    return f"{json.dumps(lookup)}.get({operand}, '')", domain


def compile_calculations(compiler, values, outputs, *, integers_only=False, answer_inputs=None):
    """Resolve operands at the write. Keep unrelated text pipes on their own path."""
    calculated, inputs = {}, {}
    # Reading the old value before or at its own write is unambiguous.
    # After a sibling write the operand could mean its old or new value.
    written = set(outputs) - values.keys()

    def source(key):
        if isinstance(key, tuple):
            if answer_inputs is None:
                return None
            qid, row = key
            item = compiler.score_slider_row(qid, row)
            if item is None:
                return None
            question, _ = compiler.earlier_answers[qid]
            low, high = item.min_value, item.max_value
            if (
                not question.validation or question.validation.force_response is not True
                or question.validation.raw.get("ForceResponseType") not in (None, "ON")
                or compiler.referenced[qid] != 1 or qid in compiler.duplicate_qids
                or compiler.raw[qid].get("Randomization")
                or low is None or high is None or not low <= high < low + _LIMIT
                or max(abs(low), abs(high)) >= 10**12 or int(low) != low or int(high) != high
            ):
                return None
            answer_inputs[f"q://{qid}/ChoiceNumericEntryValue/{row}"] = item.question_name
            return item.question_name, {str(i) for i in range(int(low), int(high) + 1)}
        if key in written or key not in compiler.fields:
            return None
        name, domain = compiler.fields[key]
        if name in compiler.score_domains:
            domain = compiler.score_domains[name]
        elif not domain or compiler.guaranteed_field_domains.get(key) != domain:
            return None
        # Within a taken branch an earlier write may have a blank
        # fallback only on the other path. Keep outer/sibling reads optional.
        if "" in domain and compiler.branch_domains.get(name) and "" not in compiler.branch_domains[name]:
            domain = domain - {""}
        if any(v and not _NUMBER.fullmatch(v) for v in domain):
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
        elif kind == "linear":
            result = _linear(first, source)
        elif integers_only:
            field = arithmetic_field(second)
            if not field and "." in second:
                return None
            result = _linear([(1, first), (1, field[1] if field else int(second))], source)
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
