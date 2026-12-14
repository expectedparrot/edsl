"""Routing on a submitted pick, group and rank response."""

from ..in_page_conditions import literal


def group_rank_condition(question, choice: str, group: str, *, selected: bool = True) -> str:
    """Match membership at any rank. A skipped question matches neither direction."""
    if question.question_type != "group_rank":
        raise ValueError("Expected a group_rank question")
    if choice not in question.question_options or group not in question.group_labels:
        raise ValueError("Choose an existing item and group")
    if not isinstance(selected, bool):
        raise ValueError("selected must be a boolean")
    name = question.question_name
    key = literal(group)
    cell = f"{name}.answer[{key}]"
    op = "in" if selected else "not in"
    return (
        f"'{{{{ {name} is defined and {name}.answer is mapping "
        f"and {key} in {name}.answer and {cell} is sequence and {cell} is not string "
        f"and {cell} is not mapping and {literal(choice)} {op} {cell} }}}}' == 'True'"
    )
