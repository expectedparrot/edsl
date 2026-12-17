"""Find literal labels in authored survey rules that no longer match a choice."""

import ast
import re
import shlex


def _answer_name(node):
    # A simple {{ question.answer }} is represented by two singleton sets in
    # Python's expression tree. Decode only that form, never execute the rule.
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        # A quoted interpolation of a fixed text choice is still that answer.
        quoted = re.fullmatch(r"\{\{\s*([^\W\d]\w*)\.answer\s*\}\}", node.value)
        return quoted.group(1) if quoted else None
    if isinstance(node, ast.Set) and len(node.elts) == 1:
        inner = node.elts[0]
        if isinstance(inner, ast.Set) and len(inner.elts) == 1:
            node = inner.elts[0]
    if isinstance(node, ast.Attribute) and node.attr == "answer":
        node = node.value
    if isinstance(node, ast.Name):
        return node.id


def _literal_comparisons(expression):
    """Yield (answer name, literal, supported question types) for direct comparisons."""
    try:
        tree = ast.parse(expression, mode="eval")
    except (SyntaxError, ValueError):
        return
    single = ("multiple_choice", "yes_no")
    pending = [tree.body]
    while pending:
        comparison = pending.pop()
        if isinstance(comparison, ast.BoolOp):
            pending.extend(reversed(comparison.values))
            continue
        if isinstance(comparison, ast.UnaryOp) and isinstance(comparison.op, ast.Not):
            pending.append(comparison.operand)
            continue
        if not isinstance(comparison, ast.Compare):
            continue
        left = comparison.left
        for op, right in zip(comparison.ops, comparison.comparators):
            if isinstance(op, (ast.Eq, ast.NotEq)):
                yield _answer_name(left), right, single
                yield _answer_name(right), left, single
            elif isinstance(op, (ast.In, ast.NotIn)):
                if isinstance(right, (ast.List, ast.Tuple, ast.Set)):
                    for item in right.elts:
                        yield _answer_name(left), item, single
                # Checkbox answers are collections of the selected labels.
                yield _answer_name(right), left, ("checkbox",)
            left = right


def rename_rule_label(expression, name, question_type, old, new):
    """Replace only literal source spans compared with this question's answer."""
    spans = {
        (node.lineno, node.col_offset, node.end_lineno, node.end_col_offset)
        for answer, node, types in _literal_comparisons(expression)
        if answer == name and question_type in types
        and isinstance(node, ast.Constant) and node.value == old
    }
    if not spans:
        return expression

    # In a chain, one literal can also be the operand of a different comparison.
    # Editing that shared literal could silently change an unrelated condition.
    for node in ast.walk(ast.parse(expression, mode="eval")):
        if isinstance(node, ast.Compare) and len(node.ops) > 1:
            for operand in node.comparators[:-1]:
                for term in ast.walk(operand):
                    if isinstance(term, ast.Constant) and (
                        term.lineno, term.col_offset, term.end_lineno, term.end_col_offset
                    ) in spans:
                        raise ValueError(f"Review the shared literal in this chained rule before renaming: {expression}")

    # AST columns are UTF-8 byte offsets. Preserve surrounding text and Jinja.
    source = expression.encode("utf-8")
    starts = [0]
    for line in source.splitlines(keepends=True):
        starts.append(starts[-1] + len(line))
    for line, col, end_line, end_col in sorted(spans, reverse=True):
        start, end = starts[line - 1] + col, starts[end_line - 1] + end_col
        source = source[:start] + repr(new).encode("utf-8") + source[end:]
    return source.decode("utf-8")


def _static_text(value):
    return isinstance(value, str) and not any(tag in value for tag in ("{{", "{%", "{#"))


def review_routing_labels(survey, *, source=None):
    """Return the scope of the static choice check and any missing labels."""
    fixed = {}
    free_text = {q.question_name for q in survey.questions if q.question_type == "free_text"}
    for question in survey.questions:
        if question.question_type not in ("multiple_choice", "yes_no", "checkbox"):
            continue
        options = question.question_options
        if (
            isinstance(options, list) and options and all(_static_text(option) for option in options)
            and not getattr(question, "permissive", False)
            and not getattr(question, "probabilistic_response", None)
        ):
            fixed[question.question_name] = question
    warnings = []
    open_answers = []
    open_count = checked = checked_rules = 0
    rules = survey.rule_collection.non_default_rules
    names = survey.question_names
    for rule in rules:
        checked_before = checked
        at = names[rule.current_q]
        seen = set()
        for name, literal, types in _literal_comparisons(rule.expression):
            if not isinstance(literal, ast.Constant) or not _static_text(literal.value):
                continue
            label = literal.value
            if (name, label) in seen:
                continue
            if name in free_text:
                seen.add((name, label))
                open_count += 1
                if len(open_answers) < 10:
                    open_answers.append({"rule_question": at, "answer_question": name, "literal": label})
                continue
            question = fixed.get(name)
            if question is None or question.question_type not in types:
                continue
            seen.add((name, label))
            checked += 1
            choices = question.question_options
            if label in choices:
                continue
            phase = "before" if rule.before_rule else "after"
            warnings.append({
                "code": "UNKNOWN_ROUTING_LABEL",
                "message": f"The {phase}-answer rule on {at!r} compares {name!r} with {label!r}, which is absent from its choices.",
                "rule_question": at,
                "phase": phase,
                "priority": rule.priority,
                "expression": rule.expression,
                "answer_question": name,
                "label": label,
                "choices": choices[:20],
                "choice_count": len(choices),
                "suggestion": "Check the intended answer label and verify the affected paths. To export the rule locations and old labels, use ep validate --file SURVEY.ep --warnings-csv review.csv --warning-code UNKNOWN_ROUTING_LABEL --warning-column rule_question --warning-column label.",
            })
        if checked > checked_before:
            checked_rules += 1
    summary = {
        "fixed_choice_labels_checked": checked,
        "unknown_fixed_choice_labels": len(warnings),
        "rules_without_a_fixed_choice_check": len(rules) - checked_rules,
        "free_text_comparison_count": open_count,
        "free_text_comparisons": open_answers,
    }
    if open_count:
        summary["free_text_note"] = "Respondents can type these values. A comparison against a free-text answer does not require a matching choice label."
    if source and rules:
        summary["export_example"] = shlex.join([
            "ep", "validate", "--file", str(source), "--warnings-csv", "review.csv",
            "--warning-code", "UNKNOWN_ROUTING_LABEL",
            "--warning-column", "rule_question", "--warning-column", "label",
        ])
    return summary, warnings
