"""Translate additive QSF category scores at the point where the flow reads them."""

import json
import re

from .choices import sampled_matrix_keys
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
    if matrix and raw.get("QuestionType") == "SBS":
        from .side_by_side import graded_column

        try:
            column, order = graded_column(raw)
        except ValueError:
            return None
        rows = _label_map(question.choices)
        if list(rows.values()) != item.question_items or len(order) != len(item.question_options):
            return None
        options = dict(zip(order, item.question_options))
        # The parent stores the option in SeriesID. Normalize it once for
        # the ordinary matrix lookup below. The child is only a witness.
        grades = [
            (dict(ChoiceID=cell["ChoiceID"], AnswerID=cell["SeriesID"]), value)
            for cell, value in grades
        ]
    elif matrix:
        if (
            raw.get("QuestionType") != "Matrix"
            or raw.get("Selector") != "Likert"
            or raw.get("SubSelector") not in ("SingleAnswer", "DL", "DND", "SACV")
        ):
            return None
        rows = sampled_matrix_keys(question, raw, item)
        if rows is None:
            rows = _label_map(question.choices)
            if sorted(rows.values()) != sorted(item.question_items):
                return None
        options = _label_map(question.scale)
    elif item.question_type == "multiple_choice" and raw.get("QuestionType") == "MC":
        keys = {c.id: "choice_" + c.id for c in question.choices}
        # Piped radio captions can coincide. A keyed question submits the
        # stable choice ID even if the respondent sees identical captions.
        if set(item.data.get("option_labels") or item.data.get("option_content") or {}) == set(keys.values()):
            options = keys
        else:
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
        if qid not in earlier or placements[qid] != 1:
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


def rotation_scores(compiler, root):
    """Find an immediate score read after choosing one complete block order."""
    from .randomization import distinct_draw_visits, uses_source_order
    from .treatment import numeric_field_values

    found = {}
    if not compiler.literal_writes or not compiler.allocation_scope or root.type != "root":
        return found

    def balanced(node):
        return (
            node.type == "randomizer" and node.randomizer and node.randomizer.evenly
            and node.randomizer.present == 1 and len(node.children) > 1
            and compiler.plain_draw(node) and distinct_draw_visits(node)
        )

    containers = [root]
    for parent in root.children:
        if balanced(parent):
            containers.extend(c for c in parent.children if c.type == "group")
    for container in containers:
        for draw, write in zip(container.children, container.children[1:]):
            if (
                write.type != "embedded_data" or not balanced(draw)
                or not isinstance(write.raw.get("EmbeddedData"), list)
                or len(write.raw["EmbeddedData"]) != 1
                or not (values := numeric_field_values(write, compiler.writers))
                or not compiler.supports_positioned_literal(write)
            ):
                continue
            key, value = next(iter(values.items()))
            match = _SCORE.match(value)
            if not match or value not in (match[0], match[0] * 2):
                continue
            token = match[0]
            if compiler.writer_spellings[key.casefold()] != 1 or write.raw.get("BranchLogic"):
                continue
            orders = []
            for arm in draw.children:
                if arm.type != "group" or not arm.children or any(
                    step.type not in ("block", "standard") or step.block_id not in compiler.blocks
                    for step in arm.children
                ):
                    break
                orders.append([step.block_id for step in arm.children])
            if len(orders) != len(draw.children):
                continue
            blocks = set(orders[0])
            if not all(len(ids) == len(blocks) and set(ids) == blocks for ids in orders):
                continue
            if any(
                compiler.block_placements[b] != len(orders) or not uses_source_order(compiler.blocks[b])
                for b in blocks
            ):
                continue
            found[id(write)] = draw, key, token, value != token
    return found


def rotation_prompt(text, bindings):
    """Resolve a saved score and direct integer multiples in visible text."""
    if not bindings or "gr://" not in text or re.search(r"<[^>]*\$e?\{", text):
        return text
    for token, name in bindings.items():
        product = re.compile(r"\$e\{\s*" + re.escape(token[2:-1]) + r"\s*\*\s*([1-9][0-9]{0,8})\s*\}")
        text = product.sub(lambda m: "{{ (" + name + ".answer | int) * " + m[1] + " }}", text)
    if "$e{" in text:
        return text
    for token, name in bindings.items():
        text = text.replace(token, "{{ " + name + ".answer }}")
    return text


def rotation_expression(compiler, draw, token):
    """Select the grade from the allocated copy, even on a replay with stale answers."""
    if not compiler.assignments:
        return None
    plan = compiler.assignments[-1]
    if plan.get("kind") != "balanced_allocation" or plan.get("flow_id") != draw.id:
        return None
    allocator = plan["question"]
    visits = {fid: (rows, errors) for _, fid, _, rows, errors, _ in compiler.occurrences}
    category = _SCORE.fullmatch(token)[1]
    inputs, terms = {}, []
    for index, arm in enumerate(draw.children):
        rows = {}
        for step in arm.children:
            if step.id not in visits:
                return None
            answers, errors = visits[step.id]
            for qid, pair in answers.items():
                raw = compiler.raw[qid]
                cells = raw.get("GradingData") or []
                if not isinstance(cells, list):
                    return None
                if not any(
                    isinstance(cell, dict) and isinstance(cell.get("Grades"), dict)
                    and category in cell["Grades"] for cell in cells
                ):
                    continue
                if (
                    qid in errors or qid in rows or compiler.question_placements[qid] != len(draw.children)
                    or raw.get("DisplayLogic") or raw.get("InPageDisplayLogic")
                    or len(pair[1]) != 1 or pair[1][0].question_type != "multiple_choice"
                ):
                    return None
                rows[qid] = pair
        # Check all graded questions reached to this point. An earlier,
        # unrelated contribution to this category must prevent partial scoring.
        expression = score_expression(
            token, compiler.raw, rows, {qid: 1 for qid in rows}, compiler.referenced
        )
        if not expression:
            return None
        inputs[str(index)] = {qid: items[0].question_name for qid, (_, items) in rows.items()}
        terms.append(f"({expression[2:-2]}) if {allocator} is defined and {allocator}.answer == '{index}' else 0")
    return "{{ [" + ", ".join(terms) + "] | sum }}", dict(
        rotation_flow_id=draw.id, allocation_question=allocator, rotation_inputs=inputs,
    )


def shuffled_quizzes(compiler, children):
    """Index complete quiz shuffles with one initial score and guarded retries.

    Each attempt writes the same category to the same field. A retry may
    have instructions before its draw, but no intervening writes or exits.
    """
    from .treatment import category_defaults, writer_counts

    groups = {}
    for index, node in enumerate(children):
        retry = node.type == "branch"
        if retry:
            if len(node.children) < 2 or any(
                child.type not in ("block", "standard") for child in node.children[:-2]
            ):
                continue
            draw, write = node.children[-2:]
        elif node.type == "embedded_data" and index:
            draw, write = children[index - 1], node
        else:
            continue
        if (draw.type != "randomizer" or not draw.randomizer
                or len(draw.children) < 2 or draw.randomizer.present != len(draw.children)
                or not all(c.type in ("block", "standard") for c in draw.children)
                or write.type != "embedded_data" or not isinstance(write.raw.get("EmbeddedData"), list)
                or len(write.raw["EmbeddedData"]) != 1
                or not isinstance(write.raw["EmbeddedData"][0], dict)
                or not compiler.supports_positioned_literal(write)):
            continue
        counts = writer_counts(write)
        if len(counts) != 1 or not (values := category_defaults(write, counts)):
            continue
        key, token = next(iter(values.items()))
        group = (key, token, frozenset(c.block_id for c in draw.children))
        if len(group[2]) == len(draw.children):
            groups.setdefault(group, []).append((draw, write, retry))

    result = {}
    for (key, token, blocks), attempts in groups.items():
        if (len(attempts) < 2 or attempts[0][2] or not all(a[2] for a in attempts[1:])
                or len(attempts) != compiler.writer_spellings[key.casefold()]
                or any(compiler.block_placements[b] != len(attempts) for b in blocks)):
            continue
        for draw, write, retry in attempts:
            result[id(write)] = (draw, key, token, retry)
    return result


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


def visit_scores(compiler, node, values, *, shuffle=None):
    """Score only the latest complete visit to a repeated quiz.

    Single-choice questions are required. Conditional items may be hidden by
    a stable treatment. A hidden item has no submitted answer and scores zero.
    A future or unrelated block must never supply part of this attempt.
    """
    before = shuffle if shuffle is not None else compiler.score_predecessors.get(id(node))
    if not before or not compiler.occurrences:
        return None
    blocks = shuffle.children if shuffle else [before]
    current = compiler.occurrences[-len(blocks):]
    if len(current) != len(blocks) or current[-1][2] != len(compiler.items):
        return None
    if shuffle and not any(
        plan.get("kind") == "block_order" and plan.get("flow_id") == shuffle.id and not plan.get("sample_size")
        and compiler.order_occurrences.get(plan["name"]) == current
        for plan in compiler.order_plans
    ):
        return None
    rows = {}
    visits = compiler.block_placements[blocks[0].block_id]
    for child, (block, fid, _, answers, issues, domains) in zip(blocks, current):
        if (visits < 2 or child.id != fid or child.block_id != block.id
                or compiler.block_placements[block.id] != visits or issues
                or (fid, block.id) in compiler.layout_blocks or rows.keys() & answers.keys()):
            return None
        rows.update(answers)
    categories = {key: _SCORE.fullmatch(value) for key, value in values.items()}
    if not all(categories.values()):
        return None
    names = {match[1] for match in categories.values()}
    inputs = {}
    # Direct score pipes after a shuffled retry reuse this snapshot.
    # A later graded question outside the pool would make it stale.
    placed = compiler.question_placements if shuffle else compiler.referenced
    for qid, raw in compiler.raw.items():
        if not placed[qid] or not raw.get("GradingData"):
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
            if shuffle:
                return None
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
    block_ids = {child.block_id for child in blocks}
    for qid, name in inputs.items():
        previous = []
        for earlier, _, _, prior_rows, _, _ in reversed(compiler.occurrences[:-len(blocks)]):
            if earlier.id not in block_ids or (shuffle and qid not in prior_rows):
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
    return expressions, dict(visit_flow_id=before.id, score_inputs=inputs), defaults
