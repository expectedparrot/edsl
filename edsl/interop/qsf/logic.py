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
    if len(parts) == 1:
        return parts[0]
    # A mixture at one level needs an explicit precedence or nesting policy.
    if len(operators) != 1 or not operators <= {"and", "or"}:
        return None
    (op,) = operators
    return combine(op, parts)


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
    outer = set()
    for index, group in enumerate(groups):
        if index:
            kind = group.get("Type")
            if kind not in ("AndIf", "ElseIf"):
                return None
            outer.add("and" if kind == "AndIf" else "or")
        tests = _numbered(group, {"Type"})
        if not tests:
            return None
        inside = set()
        for position, test in enumerate(tests):
            # Legacy exports use the spelling Conjuction.
            join = test.get("Conjuction", test.get("Conjunction"))
            if "Conjunction" in test and test["Conjunction"] != join:
                return None
            if position:
                inside.add(
                    {"And": "and", "Or": "or"}.get(join)
                    if isinstance(join, str)
                    else None
                )
            elif join is not None:
                return None
        parts.append(_join([compile_test(test) for test in tests], inside, combine))
    return _join(parts, outer, combine)
