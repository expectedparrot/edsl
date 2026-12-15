"""Translate additive QSF category scores at the point where the flow reads them."""

import json
import re

from .questions import labels


_SCORE = re.compile(r"\$\{gr://(SC_[A-Za-z0-9_]+)/Score\}")


def _text(label):
    # A label can itself contain template delimiters.
    return (
        json.dumps(label, ensure_ascii=False)
        .replace("{", r"\u007b")
        .replace("}", r"\u007d")
    )


def _label_map(choices):
    return dict(zip((c.id for c in choices), labels(choices)))


def _terms(raw, mapped, grades, *, domains=None):
    question, items = mapped
    if len(items) != 1 or any(
        raw.get(key)
        for key in (
            "DynamicChoices",
            "DynamicAnswers",
            "DynamicChoicesData",
            "DynamicAnswersData",
            "ChoiceDisplayLogic",
            "QuestionJS",
        )
    ):
        return None
    item = items[0]
    matrix = item.question_type == "matrix"
    if matrix:
        if (
            raw.get("QuestionType") != "Matrix"
            or raw.get("Selector") != "Likert"
            or raw.get("SubSelector") not in ("SingleAnswer", "DL", "DND")
        ):
            return None
        rows = _label_map(question.choices)
        if sorted(rows.values()) != sorted(item.question_items):
            return None
        options = _label_map(question.scale)
    elif item.question_type == "multiple_choice" and raw.get("QuestionType") == "MC":
        options = _label_map(question.choices)
    else:
        return None
    if list(options.values()) != item.question_options:
        return None

    weights = {}
    for cell, value in grades:
        if cell.keys() - {
            "ChoiceID",
            "AnswerID",
            "Grades",
            "index",
        } or not re.fullmatch(r"-?[0-9]{1,12}", str(value)):
            return None
        choice = str(cell.get("ChoiceID"))
        if matrix:
            if choice not in rows:
                return None
            row, option = rows[choice], str(cell.get("AnswerID"))
        else:
            if "AnswerID" in cell:
                return None
            row, option = None, choice
        table = weights.setdefault(row, {})
        if option not in options or options[option] in table:
            return None
        table[options[option]] = int(value)

    terms = []
    name = item.question_name
    for row, table in weights.items():
        if domains is not None:
            domains.append({0, *table.values()})
        lookup = "{" + ", ".join(f"{_text(k)}: {v}" for k, v in table.items()) + "}"
        answer = f"{name}.answer"
        guard = f"{name} is defined"
        if matrix:
            guard += f" and {answer} is mapping and {_text(row)} in {answer}"
            answer += f"[{_text(row)}]"
        # The renderer supplies a placeholder object for a skipped input.
        # Only submitted choice labels can be keys in the grading table.
        guard += f" and {answer} is string"
        terms.append(f"({lookup}.get({answer}, 0) if {guard} else 0)")
    return terms


_FIELD = re.compile(r"\$\{e://Field/(\w+)\}")


def arithmetic_field(operand):
    """Recognize a complete field operand in arithmetic or a numeric cutoff."""
    return re.fullmatch(r"\$\{e://[Ff]ield/(\w+)\}", operand) or re.fullmatch(
        r"e://[Ff]ield/(\w+)", operand
    )


def score_expression(value, sources, earlier, placements, referenced, *, fields=None, domains=None):
    """Read one category or a sum of prior integer fields and category scores."""
    operands = [value]
    if value.startswith("$e{") and value.endswith("}"):
        operands = [part.strip() for part in value[3:-1].split("+")]
        if len(operands) < 2:
            return None
    terms = []
    for operand in operands:
        match = _SCORE.fullmatch(operand)
        if match:
            category = _category_terms(match[1], sources, earlier, placements, referenced, domains=domains)
            if not category:
                return None
            terms.extend(category)
            continue
        field = arithmetic_field(operand)
        if len(operands) == 1 or not field or not fields or field[1] not in fields:
            return None
        name, domain = fields[field[1]]
        if not domain or not all(
            isinstance(item, str) and re.fullmatch(r"-?(?:0|[1-9][0-9]{0,11})", item)
            for item in domain
        ):
            return None
        if domains is not None:
            domains.append({int(item) for item in domain})
        terms.append(f"({name}.answer | int)")
    return "{{ [" + ", ".join(terms) + "] | sum }}"


def score_prompt(text, sources, earlier, placements, referenced):
    """Bind direct integer totals in visible text, only as a complete set."""
    tokens = list(_SCORE.finditer(text))
    if (
        not tokens or len(tokens) != text.count("${gr:")
        or "$e{" in text or re.search(r"<[^>]*\$\{gr:", text)
    ):
        return text
    expressions = {}
    for match in tokens:
        token = match[0]
        expression = score_expression(token, sources, earlier, placements, referenced)
        if not expression:
            return text
        # The HTML-to-text conversion runs after this substitution. Do
        # not interpret labels as markup or decode literal entities twice.
        expressions[token] = (
            expression.replace("&", r"\u0026").replace("<", r"\u003c").replace(">", r"\u003e")
        )
    return _SCORE.sub(lambda m: expressions[m[0]], text)


def _category_terms(category, sources, earlier, placements, referenced, *, domains=None):
    """Only use uniquely placed inputs that have already been reached."""
    terms = []
    for qid, raw in sources.items():
        if not referenced[qid] or not raw.get("GradingData"):
            continue
        cells = raw["GradingData"]
        if not isinstance(cells, list):
            return None
        grades = []
        for cell in cells:
            if not isinstance(cell, dict):
                return None
            scores = cell.get("Grades")
            if scores == []:
                continue
            if not isinstance(scores, dict):
                return None
            if category in scores:
                grades.append((cell, scores[category]))
        if not grades:
            continue
        if placements[qid] != 1 or qid not in earlier:
            return None
        contributions = _terms(raw, earlier[qid], grades, domains=domains)
        if not contributions:
            return None
        terms.extend(contributions)
    return terms


def integer_score_condition(logic, score_fields, *, negate=False):
    """Normalize integer score cutoffs so complementary writes can be proved."""
    from .logic import boolean_expression

    def cutoff(test):
        field, value = test.get("LeftOperand"), test.get("RightOperand")
        op = test.get("Operator")
        if (
            test.get("LogicType") != "EmbeddedField"
            or not isinstance(field, str)
            or field not in score_fields
            or not isinstance(value, str)
            or not re.fullmatch(r"-?[0-9]{1,12}", value)
            or op not in ("LessThan", "LessThanOrEqual", "GreaterThan", "GreaterThanOrEqual")
        ):
            return None
        # On an integer scale, <= 3 and < 4 have the same boundary.
        boundary = int(value) + int(op in ("LessThanOrEqual", "GreaterThan"))
        below = op in ("LessThan", "LessThanOrEqual")
        return ("below" if below != negate else "at_least", field, boundary)

    def combine(op, terms):
        if negate:
            op = "or" if op == "and" else "and"
        return op, tuple(sorted(terms))

    return boolean_expression(logic, cutoff, combine)


def scored_visits(root):
    """Index writes immediately after a block, within the same ordered flow."""
    result = {}
    pending = [root]
    while pending:
        parent = pending.pop()
        if parent.type not in ("root", "branch"):
            continue
        pending.extend(parent.children)
        for before, after in zip(parent.children, parent.children[1:]):
            if before.type in ("block", "standard") and after.type == "embedded_data":
                result[id(after)] = before
    return result


def visit_scores(compiler, node, values):
    """Score only the latest complete visit to a repeated quiz.

    Single-choice questions are required. Conditional items may be hidden by
    a stable treatment. A hidden item has no submitted answer and scores zero.
    A future or unrelated block must never supply part of this attempt.
    """
    before = compiler.score_predecessors.get(id(node))
    if not before or not compiler.occurrences:
        return None
    block, fid, end, rows, issues, domains = compiler.occurrences[-1]
    visits = compiler.block_placements[block.id]
    if (visits < 2 or before.id != fid or before.block_id != block.id
            or end != len(compiler.items) or issues or (fid, block.id) in compiler.layout_blocks):
        return None
    categories = {key: _SCORE.fullmatch(value) for key, value in values.items()}
    if not all(categories.values()):
        return None
    names = {match[1] for match in categories.values()}
    inputs = {}
    for qid, raw in compiler.raw.items():
        if not compiler.referenced[qid] or not raw.get("GradingData"):
            continue
        cells = raw["GradingData"]
        if not isinstance(cells, list) or not all(
            isinstance(c, dict) and (isinstance(c.get("Grades"), dict) or c.get("Grades") == [])
            for c in cells
        ):
            return None
        if not any(names.intersection(c["Grades"]) for c in cells):
            continue
        if qid not in rows or compiler.question_placements[qid] != visits:
            return None
        question, items = rows[qid]
        if (len(items) != 1 or items[0].question_type != "multiple_choice"
                or not question.validation or question.validation.force_response is not True
                or raw.get("DefaultChoices") or raw.get("SkipLogic")
                or question.validation.raw.get("ForceResponseType") not in (None, "ON")):
            return None
        if raw.get("DisplayLogic"):
            # Retry only when the same assignment controls every visit.
            from .logic import boolean_expression

            def stable(test):
                key = test.get("LeftOperand")
                if (test.get("LogicType") == "EmbeddedField" and isinstance(key, str)
                        and key in domains and compiler.writer_spellings[key.casefold()] == compiler.writers[key]
                        and key not in compiler.stratified_fields and key not in compiler.conditional_fields
                        and compiler.condition_test(test) is not None):
                    return "known"
                return None

            if not boolean_expression(raw["DisplayLogic"], stable):
                return None
        inputs[qid] = items[0].question_name
    if not inputs:
        return None
    # The placement check above proves one placement per visit. Reuse the
    # ordinary grading rules on precisely the rows of this visit.
    expressions = {}
    for key, value in values.items():
        expression = score_expression(
            value, compiler.raw, rows, {qid: 1 for qid in inputs}, compiler.referenced,
        )
        if not expression:
            return None
        expressions[key] = expression
    defaults = {}
    for qid, name in inputs.items():
        previous = []
        for earlier, _, _, prior_rows, _, _ in reversed(compiler.occurrences[:-1]):
            if earlier.id != block.id:
                continue
            if qid not in prior_rows or len(prior_rows[qid][1]) != 1:
                return None
            source = prior_rows[qid][1][0]
            if (source.question_type != "multiple_choice"
                    or source.question_options != rows[qid][1][0].question_options):
                return None
            previous.append(source.question_name)
        if previous:
            defaults[name] = {"preselect_from": previous}
    return expressions, dict(visit_flow_id=fid, score_inputs=inputs), defaults
