"""Compile grouped display and branch conditions from a Qualtrics BooleanExpression."""


def _numbered(node, metadata):
    if not isinstance(node, dict):
        return []
    count = len(node.keys() - metadata)
    keys = [str(i) for i in range(count)]
    if node.keys() - metadata != set(keys):
        return []
    values = [node[k] for k in keys]
    return values if all(isinstance(value, dict) for value in values) else []


def _format_rule(op, parts):
    return f" {op} ".join(f"({part})" for part in parts)


def _join(parts, operators, combine):
    if not parts or any(part is None or part == "" for part in parts):
        return None
    if any(op not in ("and", "or") for op in operators):
        return None

    # Qualtrics evaluates AND before OR, both within and between logic sets.
    # Preserve each set as a single operand, including for live form predicates.
    def conjunction(terms):
        return terms[0] if len(terms) == 1 else combine("and", terms)

    alternatives = []
    terms = [parts[0]]
    for op, part in zip(operators, parts[1:], strict=True):
        if op == "or":
            alternatives.append(conjunction(terms))
            terms = []
        terms.append(part)
    alternatives.append(conjunction(terms))
    return alternatives[0] if len(alternatives) == 1 else combine("or", alternatives)


def boolean_expression(logic, compile_test, combine=_format_rule):
    """Combine translated tests using the authored groups and conjunctions."""
    if (
        not isinstance(logic, dict)
        or logic.get("Type") != "BooleanExpression"
        or logic.get("inPage") not in (None, False, "false", "False")
    ):
        return None
    groups = _numbered(logic, {"Type", "inPage"})
    if not groups or groups[0].get("Type") != "If":
        return None
    parts = []
    outer = []
    for index, group in enumerate(groups):
        if index:
            kind = group.get("Type")
            if kind not in ("AndIf", "ElseIf"):
                return None
            outer.append("and" if kind == "AndIf" else "or")
        tests = _numbered(group, {"Type"})
        if not tests:
            return None
        inside = []
        for position, test in enumerate(tests):
            # Legacy exports use the spelling Conjuction.
            join = test.get("Conjuction", test.get("Conjunction"))
            if "Conjunction" in test and test["Conjunction"] != join:
                return None
            if position:
                inside.append(
                    {"And": "and", "Or": "or"}.get(join)
                    if isinstance(join, str)
                    else None
                )
            elif join is not None:
                return None
        parts.append(_join([compile_test(test) for test in tests], inside, combine))
    return _join(parts, outer, combine)


def constant_display_condition(logic, questions):
    """Resolve a question's complementary exposure tests even before its first use."""
    def exposure(test):
        qid = test.get("QuestionID")
        operator = test.get("Operator")
        locator = f"q://{qid}/DisplayableQuestion/1"
        if (
            test.keys() - {
                "Type", "LogicType", "QuestionID", "QuestionIDFromLocator",
                "QuestionIsInLoop", "ChoiceLocator", "LeftOperand", "Operator",
                "Description", "Conjuction", "Conjunction",
            }
            or test.get("Type") != "Expression"
            or test.get("LogicType") != "Question"
            or not isinstance(qid, str)
            or qid not in questions
            or test.get("QuestionIsInLoop") not in (None, "no")
            or test.get("QuestionIDFromLocator", qid) != qid
            or test.get("ChoiceLocator") != locator
            or test.get("LeftOperand", locator) not in (locator, f"q://{qid}/QuestionDisplayed")
            or operator not in ("Displayed", "NotDisplayed")
        ):
            return None
        return qid, operator

    def complement(op, parts):
        if len(parts) == 2 and all(isinstance(p, tuple) for p in parts):
            (left, a), (right, b) = parts
            if left == right and a != b:
                return "True" if op == "or" else "False"
        return None

    result = boolean_expression(logic, exposure, complement)
    return result if isinstance(result, str) else None
