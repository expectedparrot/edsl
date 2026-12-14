"""Native routing rules for submitted matrix responses."""

from ..in_page_conditions import literal


def matrix_column_condition(matrix, option: str, operator: str, count: int) -> str:
    """Compare the number of rows selecting an option to a nonnegative count.

    Use the returned expression in a survey rule after the matrix is submitted.
    A skipped matrix never matches, including for a comparison with zero.
    A partial response counts each matching row once, even for checkbox matrices.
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
    for label in matrix.question_items:
        key = literal(label)
        cell = f"{name}.answer[{key}]"
        selected = (
            f"{cell} is sequence and {cell} is not string and {column} in {cell}"
            if multiple else f"{cell} == {column}"
        )
        terms.append(f"1 if {key} in {name}.answer and {selected} else 0")
    total = "[" + ", ".join(terms) + "] | sum"
    return (
        "'{{ " + name + " is defined and " + name + ".answer is mapping and "
        + f"{total} {operator} {count}" + " }}' == 'True'"
    )
