"""Native routing rules for submitted matrix responses."""

from ..in_page_conditions import literal


def matrix_column_condition(matrix, option: str, operator: str, count: int, *, row_rules=None) -> str:
    """Compare the number of rows selecting an option to a nonnegative count.

    Use the returned expression in a survey rule after the matrix is submitted.
    A skipped matrix never matches, including for a comparison with zero.
    A partial response counts each matching row once, even for checkbox matrices.
    For conditional rows, pass visibility rule expressions keyed by stable row ID.
    Missing keys denote always-visible rows. Hidden answers never count after edits.
    """
    multiple = matrix.question_type == "checkbox_matrix"
    if matrix.question_type != "matrix" and not multiple:
        raise ValueError("Expected a matrix or checkbox_matrix question")
    if not isinstance(option, str) or option not in matrix.question_options:
        raise ValueError("Choose a column label from the matrix options")
    if operator not in ("==", "!=", "<", "<=", ">", ">="):
        raise ValueError("Expected a comparison operator")
    if type(count) is not int or count < 0:
        raise ValueError("Expected a nonnegative integer count")

    name = matrix.question_name
    column = literal(option)
    terms = []
    rows = matrix.question_items
    if isinstance(rows, str):
        if not row_rules or not matrix.item_labels:
            raise ValueError("A dynamic matrix needs stable row labels and visibility rules")
        rows = list(matrix.item_labels)
    if row_rules is not None and (
        not isinstance(row_rules, dict) or row_rules.keys() - set(rows)
        or any(not isinstance(v, str) or not v.strip() for v in row_rules.values())
    ):
        raise ValueError("Visibility rules must name existing matrix rows")
    for label in rows:
        key = literal(label)
        cell = f"{name}.answer[{key}]"
        selected = (
            f"{cell} is sequence and {cell} is not string and {column} in {cell}"
            if multiple else f"{cell} == {column}"
        )
        match = f"{key} in {name}.answer and {selected}"
        if row_rules:
            match = f"{name} is defined and {name}.answer is mapping and {match}"
            # Evaluate the gate in the rule engine, where string answers are
            # quoted. Only the cell comparison belongs inside the template.
            visible = row_rules.get(label, "True")
            terms.append(f"(1 if ({visible}) and '{{{{ {match} }}}}' == 'True' else 0)")
        else:
            terms.append(f"1 if {match} else 0")
    if row_rules:
        answered = "'{{ " + name + " is defined and " + name + ".answer is mapping }}' == 'True'"
        any_visible = " or ".join(f"({row_rules.get(row, 'True')})" for row in rows)
        total = " + ".join(terms)
        return f"({answered} and ({any_visible}) and ({total}) {operator} {count})"
    total = "[" + ", ".join(terms) + "] | sum"
    return (
        "'{{ " + name + " is defined and " + name + ".answer is mapping and "
        + f"{total} {operator} {count}" + " }}' == 'True'"
    )
