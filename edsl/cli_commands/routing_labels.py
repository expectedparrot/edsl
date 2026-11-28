"""Find literal labels in authored survey rules that no longer match a choice."""

import ast


def _answer_name(node):
    # A simple {{ question.answer }} is represented by two singleton sets in
    # Python's expression tree. Decode only that form, never execute the rule.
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


def _static_text(value):
    return isinstance(value, str) and not any(tag in value for tag in ("{{", "{%", "{#"))


def routing_label_warnings(survey):
    questions = {}
    for question in survey.questions:
        if question.question_type not in ("multiple_choice", "yes_no", "checkbox"):
            continue
        options = question.question_options
        if (
            isinstance(options, list) and options and all(_static_text(option) for option in options)
            and not getattr(question, "permissive", False)
            and not getattr(question, "probabilistic_response", None)
        ):
            questions[question.question_name] = question
    warnings = []
    for rule in survey.rule_collection.non_default_rules:
        seen = set()
        for name, literal, types in _literal_comparisons(rule.expression):
            question = questions.get(name)
            if question is None or question.question_type not in types or not isinstance(literal, ast.Constant):
                continue
            label = literal.value
            choices = question.question_options
            if not _static_text(label) or label in choices or (name, label) in seen:
                continue
            seen.add((name, label))
            at = survey.question_names[rule.current_q]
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
                "suggestion": "Check the intended answer label and verify the affected paths. To export the rule locations and old labels, use ep validate --file SURVEY.ep --warnings-csv review.csv --warning-column rule_question --warning-column label.",
            })
    return warnings
