"""Translate a bounded subset of embedded arithmetic into QuestionCompute expressions."""

import json
import re

from .piping import choice_field_values
from .treatment import slider_field_expressions

_REF = r"(?:e://Field/[A-Za-z_]\w*|q://QID[0-9]+/(?:ChoiceTextEntryValue|TotalSum|SelectedChoicesRecode))"
_TOKEN = re.compile(
    rf"\s*(\$\{{{_REF}\}}|{_REF}|(?:0|[1-9][0-9]{{0,11}})(?:\.[0-9]{{1,8}})?|[-+*/()])"
)


_COORDINATE = re.compile(r"q://(QID[0-9]+)/ChoiceNumericEntryValue/([1-9][0-9]?)/([XY])")
_POINT_TOKEN = re.compile(
    r"\s*(\$\{" + _COORDINATE.pattern + r"\}"
    r"|(?:0|[1-9][0-9]{0,5})(?:\.[0-9]{1,8})?|sqrt|\^\(2\)|[-+*/()])"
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


def _deleted_binary(compiler, qid):
    raw = compiler.raw.get(qid, {})
    codes = raw.get("RecodeValues")
    choices = raw.get("Choices")
    return (
        qid in compiler.deleted_question_ids and qid not in compiler.duplicate_qids
        and not compiler.question_placements[qid] and not compiler.scripted
        and raw.get("QuestionType") == "MC" and raw.get("Selector") in ("SAVR", "SAHR", "SACOL", "DL")
        and not any(raw.get(k) for k in ("DefaultChoices", "QuestionJS", "ChoiceDisplayLogic", "SkipLogic"))
        and isinstance(codes, dict) and isinstance(choices, dict) and len(choices) == 2
        and choices.keys() == codes.keys() and set(map(str, codes.values())) == {"0", "1"}
        and all(isinstance(c, dict) and not c.get("TextEntry") for c in choices.values())
    )


def isolated_scores(compiler, node, fields):
    """Allow inference only inside a closed sequence of output-only calculations."""
    data = compiler.source_data
    if not data or compiler.duplicate_qids:
        return False
    outside = [data.get("SurveyEntry")]
    roots = []
    for element in data["SurveyElements"]:
        if element.get("Element") == "FL":
            roots.append(element["Payload"])
        elif element.get("Element") != "SQ" or element.get("PrimaryAttribute") not in compiler.deleted_question_ids:
            outside.append(element)
    if len(roots) != 1:
        return False
    root = roots[0]
    steps = root.get("Flow", [])
    starts = [i for i, step in enumerate(steps) if step.get("FlowID") == node.id]
    if len(starts) != 1 or steps[starts[0]] != node.raw:
        return False
    start = starts[0]
    outside.extend([{k: v for k, v in root.items() if k != "Flow"}, *steps[:start]])
    names = set(fields)
    # Keep a conservative superset of dependent fields. Only numeric writes
    # and branches containing nothing except such writes can extend the chain.
    for i in range(start + 1, len(steps)):
        step = steps[i]
        writes = step.get("Flow") if step.get("Type") == "Branch" else [step]
        if not writes or any(w.get("Type") != "EmbeddedData" or w.get("Flow") for w in writes):
            outside.extend(steps[i:])
            break
        for write in writes:
            for row in write.get("EmbeddedData", []):
                value = row.get("Value")
                if row.get("Type") != "Custom":
                    outside.append(row)
                    continue
                if not isinstance(value, str) or not (
                    re.fullmatch(r"-?\d+(?:\.\d+)?", value) or value.startswith("$e{")
                ):
                    return False
                names.add(row.get("Field"))
    other = json.dumps(outside, ensure_ascii=False).casefold()
    return "<script" not in other and all(
        isinstance(name, str) and name.casefold() not in other for name in names
    )


def _choice_operand(compiler, qid):
    """Use submitted option keys, including [id] keys for picture choices."""
    source = compiler.earlier_answers.get(qid)
    if not source and _deleted_binary(compiler, qid):
        return None, "0", None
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


def calculation(compiler, value, targets, *, points=False):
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
        match = (_POINT_TOKEN if points else _TOKEN).match(body, pos)
        if not match or len(tokens) >= (384 if recoded else 128):
            return None
        tokens.append(match[1])
        pos = match.end()

    if recoded and any(t == "/" or "." in t for t in tokens):
        return None
    lookups = {}
    inputs = {}
    constraints = []
    lengths = {}
    index = 0

    def operand(token):
        if token[0].isdigit():
            return token
        ref = token[2:-1] if token.startswith("${") else token
        if points:
            match = _COORDINATE.fullmatch(ref)
            if not match:
                return None
            qid, number, axis = match.groups()
            local = compiler.branch_answers.get(qid)
            if compiler.active_answer_branch:
                answer = local[1] if local and local[0] == compiler.referenced[qid] else None
            else:
                answer = compiler.earlier_answers.get(qid)
            if not answer or len(answer[1]) != 1 or qid in compiler.duplicate_qids:
                return None
            item = answer[1][0]
            if item.question_type != "image_click" or int(number) > item.min_clicks:
                return None
            name = item.question_name
            inputs[ref] = name
            lengths[name] = max(lengths.get(name, 0), int(number))
            return f"({name}.answer[{int(number) - 1}].{axis.lower()} | float)"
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
        if token in ("(", "sqrt"):
            if token == "sqrt":
                if index >= len(tokens) or tokens[index] != "(":
                    return None
                index += 1
            left = expression(0, depth + 1)
            if not left or index >= len(tokens) or tokens[index] != ")":
                return None
            index += 1
            if token == "sqrt":
                constraints.append(f"{left} >= 0")
                left = f"({left} ** 0.5)"
        elif token == "-":
            term = expression(3, depth + 1)
            left = f"(-{term})" if term else None
        else:
            left = operand(token)
        if left and index < len(tokens) and tokens[index] == "^(2)":
            # Only a literal square is accepted, never arbitrary powers.
            if "**" in left:
                return None
            left = f"(({left} | float) ** 2)"
            index += 1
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
                constraints.append(f"{right} != 0")
            if recoded and op == "*" and "0" in (left, right) and None in inputs.values():
                left = "0"
            else:
                left = f"({left} {op} {right})"
        return left

    result = expression()
    if not result or index != len(tokens) or not inputs:
        return None
    if recoded:
        # Keep every live guard. A live score may occur only in a product
        # eliminated by a zero factor, never as a surviving input to inference.
        if None in inputs.values() and ".answer" in result:
            return None
        guards = [entry[2] for entry in lookups.values() if entry[2]]
        if not guards:
            return "{{ " + result + " }}", inputs, True
    elif points:
        guards = [
            f"{name} is defined and {name}.answer is sequence and ({name}.answer | length) >= {count}"
            for name, count in lengths.items()
        ]
    else:
        guards = [
            f"{name} is defined and ({name}.answer | float(none)) is not none"
            for name in dict.fromkeys(inputs.values())
        ]
    if rounded:
        # Match the score percentage convention for positive and negative ties.
        result = f"((({result} | abs) + 0.5) | int) * (-1 if {result} < 0 else 1)"
    # Check inner expressions before using them as divisors or square root inputs.
    guard = " and ".join(guards + constraints)
    if (recoded or points) and len(result) + len(guard) > 16000:
        return None
    return "{{ " + result + " if " + guard + " else '' }}", inputs, recoded
