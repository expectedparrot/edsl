"""Translate a bounded subset of embedded arithmetic into QuestionCompute expressions."""

import json
import re

from .piping import choice_field_values
from .treatment import slider_field_expressions

_REF = r"(?:e://Field/[A-Za-z_]\w*|q://QID[0-9]+/(?:ChoiceTextEntryValue|TotalSum|SelectedChoicesRecode))"
_TOKEN = re.compile(
    rf"\s*(\$\{{{_REF}\}}|{_REF}|(?:0|[1-9][0-9]{{0,11}})(?:\.[0-9]{{1,8}})?|[-+*/()])"
)


def default_recodes(raw):
    """Infer default integers only where source IDs and display positions agree."""
    choices = raw.get("Choices")
    order = raw.get("ChoiceOrder")
    if (
        raw.get("QuestionType") != "MC" or raw.get("Selector") not in ("SAVR", "SAHR", "SACOL", "DL")
        or "RecodeValues" in raw or not isinstance(choices, dict) or not isinstance(order, list)
        or not choices or raw.get("Randomization") or raw.get("ChoiceRandomization")
        or any(not isinstance(c, dict) or set(c) != {"Display"} for c in choices.values())
    ):
        return None
    ids = [str(i) for i in range(1, len(choices) + 1)]
    if set(choices) != set(ids) or list(map(str, order)) != ids:
        return None
    return {cid: int(cid) for cid in ids}


def _choice_operand(compiler, qid):
    """Use submitted option keys, including [id] keys for picture choices."""
    source = compiler.earlier_answers.get(qid)
    if not source or compiler.question_placements[qid] != 1:
        return None
    question, items = source
    raw = compiler.raw[qid]
    if (
        len(items) != 1 or not question.validation or question.validation.force_response is not True
        or raw.get("DefaultChoices") or raw.get("SkipLogic") or raw.get("ChoiceDisplayLogic")
        or not isinstance(raw.get("Choices"), dict)
        or any(not isinstance(row, dict) or row.get("TextEntry") for row in raw["Choices"].values())
    ):
        return None
    defaults = default_recodes(raw)
    if defaults:
        raw = dict(raw, RecodeValues=defaults)
    codes = choice_field_values(question, items[0], raw, recode=True)
    if not codes or any(len(v) > 12 for v in codes.values()):
        return None
    name = items[0].question_name
    table = json.dumps({key: int(code) for key, code in codes.items()}, ensure_ascii=False)
    guard = f"{name} is defined and {name}.answer is string and {name}.answer in {table}"
    return name, f"({table}[{name}.answer])", guard


def calculation(compiler, value, targets):
    """Resolve prior numeric inputs only. Never evaluate source code."""
    if len(value) > 4096 or not (value.startswith("$e{") and value.endswith("}")):
        return None
    body = value[3:-1].strip()
    rounded = re.fullmatch(r"round\s*\((.*),\s*0\s*\)", body, re.S)
    if rounded:
        body = rounded[1].strip()
    # Products of repeated choice scores often contain many short factors.
    # Keep this extension to integer polynomials so equality tests stay exact.
    recoded = bool(re.search(r"q://QID[0-9]+/SelectedChoicesRecode", body))
    if recoded and rounded:
        return None
    tokens = []
    pos = 0
    while pos < len(body):
        match = _TOKEN.match(body, pos)
        if not match or len(tokens) >= (384 if recoded else 128):
            return None
        tokens.append(match[1])
        pos = match.end()

    if recoded and any(t == "/" or "." in t for t in tokens):
        return None
    lookups = {}
    inputs = {}
    divisors = []
    index = 0

    def operand(token):
        if token[0].isdigit():
            return token
        ref = token[2:-1] if token.startswith("${") else token
        if recoded:
            if not ref.startswith("q://") or not ref.endswith("/SelectedChoicesRecode"):
                return None
            if ref not in lookups:
                lookup = _choice_operand(compiler, ref.split("/")[2])
                if not lookup:
                    return None
                lookups[ref] = lookup
                inputs[ref] = lookup[0]
            return lookups[ref][1]
        if ref.startswith("e://Field/"):
            key = ref.split("/")[-1]
            if key in targets:
                return None
            name = compiler.numeric_field_source(key)
        elif ref.startswith("q://"):
            _, _, qid, part = ref.split("/")
            if part == "ChoiceTextEntryValue":
                name = compiler.numeric_pipe_sources.get(qid)
            else:
                if not slider_field_expressions(
                    {"value": "${" + ref + "}"}, compiler.raw,
                    compiler.earlier_answers, compiler.question_placements,
                ):
                    return None
                name = compiler.earlier_answers[qid][1][0].question_name
        else:
            return None
        if not name:
            return None
        inputs[ref] = name
        return f"({name}.answer | float)"

    def expression(precedence=0, depth=0):
        nonlocal index
        if index >= len(tokens) or depth > 16:
            return None
        token = tokens[index]
        index += 1
        if token == "(":
            left = expression(0, depth + 1)
            if index >= len(tokens) or tokens[index] != ")":
                return None
            index += 1
        elif token == "-":
            term = expression(3, depth + 1)
            left = f"(-{term})" if term else None
        else:
            left = operand(token)
        chain = 0
        while left and index < len(tokens):
            op = tokens[index]
            level = {"+": 1, "-": 1, "*": 2, "/": 2}.get(op)
            if not level or level < precedence:
                break
            chain += 1
            if recoded and chain > 32:
                return None
            index += 1
            right = expression(level + 1, depth + 1)
            if not right:
                return None
            if op == "/":
                divisors.append(f"{right} != 0")
            left = f"({left} {op} {right})"
        return left

    result = expression()
    if not result or index != len(tokens) or not inputs:
        return None
    guards = [entry[2] for entry in lookups.values()] if recoded else [
        f"{name} is defined and ({name}.answer | float(none)) is not none"
        for name in dict.fromkeys(inputs.values())
    ]
    if rounded:
        # Match the score percentage convention for positive and negative ties.
        result = f"((({result} | abs) + 0.5) | int) * (-1 if {result} < 0 else 1)"
    # Divisors were collected inside out, so even nested quotients short circuit.
    guard = " and ".join(guards + divisors)
    if recoded and len(result) + len(guard) > 16000:
        return None
    return "{{ " + result + " if " + guard + " else '' }}", inputs, recoded
