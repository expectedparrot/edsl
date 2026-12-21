"""Ordered numeric writes local to one arm of a balanced pick-one draw."""

import ast
from dataclasses import dataclass
from hashlib import sha256
import json
import math
import operator
import re

from ...questions import QuestionCompute, QuestionRandom
from .logic import boolean_expression
from .piping import choice_field_values
from .questions import make_name
from .treatment import integer_expression, supported_field_metadata


_TOKEN = re.compile(
    r"q://QID[0-9]+/TotalSum|e://Field/[a-zA-Z][a-zA-Z0-9_]*|"
    r"(?:[0-9]{1,9}(?:\.[0-9]{1,12})?|\.[0-9]{1,12})|[()+*/^-]"
)
_OPS = {ast.Add: ("+", operator.add), ast.Sub: ("-", operator.sub),
        ast.Mult: ("*", operator.mul), ast.Div: ("/", operator.truediv), ast.Pow: ("**", operator.pow)}


def _formula(text, resolve):
    """Translate only checked operations. Bound every intermediate before emitting a template."""
    if not text.startswith("$e{") or not text.endswith("}") or len(text) > 2048:
        raise ValueError
    tokens = text[3:-1].split()
    symbols, inputs = [], {}
    for part in tokens:
        pos = 0
        while pos < len(part):
            match = _TOKEN.match(part, pos)
            if not match or len(symbols) >= 96:
                raise ValueError
            token = match[0]
            pos = match.end()
            if "://" in token:
                alias = "v" + str(len(inputs))
                inputs[alias] = resolve(token)
                token = alias
            symbols.append("**" if token == "^" else token)
    # Spaces between tokens also prevent Python operators such as //.
    tree = ast.parse(" ".join(symbols), mode="eval").body

    def emit(node):
        if isinstance(node, ast.Constant) and type(node.value) in (float, int):
            return repr(node.value), node.value, node.value
        if isinstance(node, ast.Name) and node.id in inputs:
            return inputs[node.id]
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            term, lo, hi = emit(node.operand)
            return f"(-{term})", -hi, -lo
        if not isinstance(node, ast.BinOp) or type(node.op) not in _OPS:
            raise ValueError
        op, fn = _OPS[type(node.op)]
        left, a, b = emit(node.left)
        right, c, d = emit(node.right)
        if op == "/" and c <= 0 <= d:
            raise ValueError
        # Common odds conversion x / (1 + x). The repeated operand
        # cannot independently take both endpoints of its interval.
        if op == "/" and a >= 0 and right == f"(1 + {left})":
            return f"({left} / {right})", 0, 1
        if op == "**":
            if not (isinstance(node.left, ast.Constant) and 1 < a <= 10
                    and isinstance(node.right, ast.Name) and -100 <= c <= d <= 100):
                raise ValueError
            left = repr(float(a))
        bounds = [fn(x, y) for x in (a, b) for y in (c, d)]
        if not all(math.isfinite(v) and abs(v) <= 1e100 for v in bounds):
            raise ValueError
        return f"({left} {op} {right})", min(bounds), max(bounds)

    return emit(tree)


def _fields(step):
    if (step.type != "embedded_data" or step.children
            or step.raw.keys() - {"Type", "FlowID", "Description", "EmbeddedData"}):
        raise ValueError
    values = {}
    for f in step.raw.get("EmbeddedData") or ():
        if (not isinstance(f, dict) or not supported_field_metadata(f)
                or f.get("Type") != "Custom" or f.get("DataVisibility") or f.get("AnalyzeText")
                or f.get("VariableType") not in (None, "String", "Scale")
                or not isinstance(f.get("Value"), str) or not isinstance(f.get("Field"), str)
                or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", f["Field"]) or f["Field"] in values):
            raise ValueError
        values[f["Field"]] = f["Value"]
    if not values:
        raise ValueError
    return values


def _selection(test):
    if (test.get("LogicType") != "Question" or test.get("Operator") != "Selected"
            or test.get("Type") != "Expression" or test.get("QuestionIsInLoop", "no") != "no"
            or test.keys() - {"Type", "LogicType", "QuestionID", "QuestionIDFromLocator",
                              "QuestionIsInLoop", "Operator", "ChoiceLocator", "LeftOperand", "Description"}):
        return None
    path = test.get("LeftOperand")
    match = re.fullmatch(r"q://(QID[0-9]+)/SelectableChoice/([0-9]+)", str(path))
    if (match and test.get("ChoiceLocator") == path
            and test.get("QuestionID") == test.get("QuestionIDFromLocator") == match[1]):
        return match.groups()


def _decision(branch, earlier, compiler):
    if (branch.type != "branch" or len(branch.children) != 1
            or branch.raw.keys() - {"Type", "FlowID", "Description", "BranchLogic", "Flow"}):
        raise ValueError
    selected = boolean_expression(branch.branch_logic, _selection, lambda *_: None)
    if not selected or selected[0] not in earlier:
        raise ValueError
    raw = compiler.raw[selected[0]]
    if (raw.get("QuestionType") != "MC" or raw.get("Selector") not in ("SAVR", "SAHR")
            or len(raw.get("Choices") or {}) != 2 or selected[1] not in raw["Choices"]):
        raise ValueError
    return selected, _fields(branch.children[0])


@dataclass
class Batch:
    flow_ids: list
    decision: tuple | None
    branch_ids: list
    formulas: dict
    draws: dict
    inputs: set


def _review_formula(compiler, fid, key, formula):
    """Only offer a correction for one unambiguous, syntactically broken write."""
    def occurrences(step):
        return int(step.id == fid) + sum(occurrences(child) for child in step.children)

    if not isinstance(fid, str) or not fid or occurrences(compiler.source.flow) != 1:
        return None
    record = dict(
        field=key, original=formula, replacement=None,
        source_hash=sha256(json.dumps(compiler.review_source, separators=(",", ":")).encode()).hexdigest(),
    )
    compiler.formula_reviews[fid] = record
    supplied = compiler.formula_decisions.get(fid)
    if (not isinstance(supplied, dict) or not isinstance(supplied.get("replacement"), str)
            or dict(supplied, replacement=None) != record):
        return None
    return supplied["replacement"]


def verify_formula_repairs(compiler, result):
    """An accepted correction must have reached a compiled arm, including downstream writes."""
    result.arm_formula_repairs = compiler.formula_reviews
    for fid, supplied in compiler.formula_decisions.items():
        review = result.arm_formula_repairs.get(fid)
        if (not review or review["replacement"] is None or supplied != review
                or not any(a.get("kind") == "arm_calculation" and fid in a["flow_ids"]
                           and review["field"] in a["fields"] for a in result.assignments)):
            raise ValueError(
                f"Could not apply arm_formula_repairs at {fid}. Keep the draft details, "
                "confirm a valid replacement and check the full calculation chain."
            )


def _batch(compiler, steps, earlier, domains):
    step = steps[0]
    if step.type == "branch":
        if len(steps) < 2:
            raise ValueError
        decision, values = _decision(step, earlier, compiler)
        other, alternate = _decision(steps[1], earlier, compiler)
        if (steps[0].id == steps[1].id or steps[0].children[0].id == steps[1].children[0].id
                or decision[0] != other[0] or decision[1] == other[1]
                or list(values.items())[1:] != list(alternate.items())[1:]
                or list(values) != list(alternate)):
            raise ValueError
        ids = [s.children[0].id for s in steps[:2]]
    else:
        decision, values, ids = None, _fields(step), [step.id]
    batch = Batch(ids, decision, [s.id for s in steps[:2]] if decision else [], {}, {}, set())

    def resolve(token):
        if token.startswith("e:"):
            name = token.split("/")[-1]
            bounds = domains[name]
        else:
            qid = token.split("/")[2]
            raw = compiler.raw[qid]
            config = raw.get("Configuration") or {}
            if (qid not in earlier or raw.get("QuestionType") != "Slider"
                    or raw.get("Selector") != "HSLIDER" or not isinstance(config, dict)
                    or len(raw.get("Choices") or {}) != 1 or config.get("NotApplicable")):
                raise ValueError
            bounds = float(config["CSSliderMin"]), float(config["CSSliderMax"])
            if not -1e9 <= bounds[0] < bounds[1] <= 1e9:
                raise ValueError
        batch.inputs.add(token)
        return "@" + token + "@", *bounds

    for index, (key, value) in enumerate(values.items()):
        if (key in {"agent", "scenario", "model", "shared_state"}
                or key in domains or key in compiler.fields or compiler.writers[key] != len(ids)
                or compiler.writer_spellings[key.casefold()] != len(ids)):
            raise ValueError
        draw = re.fullmatch(r"\$\{rand://int/([0-9]{1,8}):([0-9]{1,8})\}", value)
        if draw and (not decision or index):
            low, high = map(int, draw.groups())
            if low >= high:
                raise ValueError
            batch.draws[key] = (low, high)
            batch.formulas[key] = None
        else:
            def checked_formula(formula, fid):
                before = batch.inputs.copy()
                try:
                    return _formula(formula, resolve)
                except SyntaxError:
                    # After the first field a paired batch shares its writes.
                    # A decision for one branch must never edit its sibling.
                    if not decision or index == 0:
                        replacement = _review_formula(compiler, fid, key, formula)
                        if replacement is not None:
                            batch.inputs = before
                            checked = _formula(replacement, resolve)
                            compiler.formula_reviews[fid]["replacement"] = replacement
                            return checked
                    compiler.report(fid, "ArmCalculation", f"Invalid arithmetic in {key}. Check operators and parentheses.")
                    raise

            expr, low, high = checked_formula(value, ids[0])
            if decision and index == 0:
                fallback, a, b = checked_formula(alternate[key], ids[1])
                expr = f"({expr} if @selected@ else {fallback})"
                low, high = min(a, low), max(b, high)
            batch.formulas[key] = expr
        domains[key] = low, high
    return batch


def calculated_arms(compiler, node):
    """Preflight complete arm-local chains before reserving a shared-state slot."""
    if compiler.scripted or compiler.duplicate_qids or not any(
        child.type == "group" and any(s.type in ("branch", "embedded_data") for s in child.children)
        for child in node.children
    ):
        return None
    plans, arms = {}, []
    try:
        for child in node.children:
            if child.type != "group":
                steps = compiler.selected_arm_steps(child)
                if not steps:
                    return None
                arms.append(steps)
                continue
            if child.raw.keys() - {"Type", "FlowID", "Description", "Flow"}:
                return None
            earlier, domains, steps = set(), {}, []
            todo = list(child.children)
            while todo:
                step = todo[0]
                if step.type in ("block", "standard"):
                    if not compiler.selected_arm_steps(step, nested=True):
                        return None
                    block = compiler.blocks[step.block_id]
                    elements = block.raw.get("BlockElements", [])
                    options = block.raw.get("Options") or {}
                    if (not isinstance(options, dict)
                            or options.get("RandomizeQuestions") not in (None, "None", False, "false")
                            or any(e.get("SkipLogic") for e in elements)):
                        return None
                    for element in elements:
                        qid = element.get("QuestionID")
                        raw = compiler.raw.get(qid, {})
                        validation = raw.get("Validation") or {}
                        visible = raw.get("DataVisibility") or {}
                        if (compiler.question_placements[qid] == 1 and isinstance(visible, dict)
                                and not visible.get("Hidden") and isinstance(validation, dict)
                                and isinstance(validation.get("Settings"), dict)
                                and validation["Settings"].get("ForceResponse") == "ON"
                                and not any(raw.get(k) for k in ("SkipLogic", "DisplayLogic", "DefaultChoices",
                                                                "ChoiceDisplayLogic", "InPageDisplayLogic",
                                                                "DynamicChoices", "DynamicChoicesData"))):
                            earlier.add(qid)
                else:
                    batch = _batch(compiler, todo, earlier, domains)
                    plans[id(step)] = batch
                    if batch.decision:
                        todo.pop(0)
                steps.append(step)
                todo.pop(0)
            if not steps:
                return None
            arms.append(steps)
    except (ValueError, SyntaxError, KeyError, TypeError, OverflowError):
        return None
    return (arms, plans) if plans and any(p.draws for p in plans.values()) else None


def emit_batch(compiler, batch, guard, arm_id):
    """Use only earlier required answers from this placement, never another arm."""
    selected = decision = None
    sources, draws, fields = {}, {}, {}
    if batch.decision:
        qid, cid = batch.decision
        source = compiler.branch_answers.get(qid)
        if not source or len(source[1][1]) != 1:
            return False
        question, items = source[1]
        item = items[0]
        labels = choice_field_values(question, item, compiler.raw[qid], recode=False)
        if not labels or len(labels) != 2:
            return False
        options = dict(zip((str(c.id) for c in question.choices), labels))
        if cid not in options:
            return False
        decision = dict(qid=qid, choice_id=cid, question=item.question_name, branch_ids=batch.branch_ids)
        selected = f"{item.question_name}.answer == {json.dumps(options[cid])}"
    for token in sorted(batch.inputs):
        if token.startswith("q:"):
            qid = token.split("/")[2]
            source = compiler.branch_answers.get(qid)
            if not source or len(source[1][1]) != 1 or source[1][1][0].question_type != "numerical":
                return False
            sources[token] = source[1][1][0].question_name
        else:
            key = token.split("/")[-1]
            if key not in batch.formulas:
                name = compiler.numeric_field_source(key)
                if not name:
                    return False
                sources[token] = name
    start = len(compiler.items)
    for key, expression in batch.formulas.items():
        name = make_name(f"qsf_{key}", batch.flow_ids[0], compiler.names)
        if key in batch.draws:
            draw = make_name(f"qsf_draw_{key}", batch.flow_ids[0], compiler.names)
            compiler.items.append(QuestionRandom(question_name=draw))
            text = integer_expression(draw, *batch.draws[key])
            draws[key] = dict(question=draw, minimum=batch.draws[key][0], maximum=batch.draws[key][1])
        else:
            for token, reader in sources.items():
                expression = expression.replace("@" + token + "@", f"({reader}.answer | float)")
            if selected:
                expression = expression.replace("@selected@", selected)
            text = "{{ " + expression + " }}"
        compiler.items.append(QuestionCompute(question_name=name, question_text=text))
        fields[key] = compiler.numeric_fields[key] = compiler.positioned_fields[key] = name
        compiler.fields[key] = name, set()
        token = "e://Field/" + key
        if token in batch.inputs:
            sources[token] = name
    compiler.field_windows.append((start, len(compiler.items) - 1))
    compiler.rules.extend((item.question_name, guard) for item in compiler.items[start:])
    compiler.assignments.append(dict(
        kind="arm_calculation", flow_id=batch.flow_ids[0], flow_ids=batch.flow_ids,
        arm_flow_id=arm_id, fields=fields, operands=sources, draws=draws,
        decision=decision,
    ))
    return True
