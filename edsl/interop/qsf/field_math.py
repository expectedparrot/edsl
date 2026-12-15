"""Translate a bounded subset of embedded arithmetic into QuestionCompute expressions."""

import re

from .treatment import slider_field_expressions

_REF = r"(?:e://Field/[A-Za-z_]\w*|q://QID[0-9]+/(?:ChoiceTextEntryValue|TotalSum))"
_TOKEN = re.compile(
    rf"\s*(\$\{{{_REF}\}}|{_REF}|(?:0|[1-9][0-9]{{0,11}})(?:\.[0-9]{{1,8}})?|[-+*/()])"
)


def calculation(compiler, value, targets):
    """Resolve prior numeric inputs only. Never evaluate source code."""
    if len(value) > 4096 or not (value.startswith("$e{") and value.endswith("}")):
        return None
    body = value[3:-1].strip()
    rounded = re.fullmatch(r"round\s*\((.*),\s*0\s*\)", body, re.S)
    if rounded:
        body = rounded[1].strip()
    tokens = []
    pos = 0
    while pos < len(body):
        match = _TOKEN.match(body, pos)
        if not match or len(tokens) >= 128:
            return None
        tokens.append(match[1])
        pos = match.end()

    inputs = {}
    divisors = []
    index = 0

    def operand(token):
        if token[0].isdigit():
            return token
        ref = token[2:-1] if token.startswith("${") else token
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
        while left and index < len(tokens):
            op = tokens[index]
            level = {"+": 1, "-": 1, "*": 2, "/": 2}.get(op)
            if not level or level < precedence:
                break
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
    guards = [
        f"{name} is defined and ({name}.answer | float(none)) is not none"
        for name in dict.fromkeys(inputs.values())
    ]
    if rounded:
        # Match the score percentage convention for positive and negative ties.
        result = f"((({result} | abs) + 0.5) | int) * (-1 if {result} < 0 else 1)"
    # Divisors were collected inside out, so even nested quotients short circuit.
    guard = " and ".join(guards + divisors)
    return "{{ " + result + " if " + guard + " else '' }}", inputs
