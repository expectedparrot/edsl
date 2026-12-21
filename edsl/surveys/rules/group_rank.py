"""Routing on a submitted pick, group and rank response."""

from ..in_page_conditions import literal


def group_rank_condition(
    question, choice: str, group: str, *, selected: bool = True, rank: int | None = None
) -> str:
    """Test membership or an exact one-based rank. A skipped question matches neither direction."""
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
    labels = cell
    if choice in question.write_in_options:
        labels = f"({cell} | ranked_card_labels([{literal(choice)}]))"
    match = f"{literal(choice)} {op} {labels}"
    if rank is not None:
        if not selected or type(rank) is not int or not 1 <= rank <= min(
            question.max_items, question.max_per_group
        ):
            raise ValueError("A placement needs a positive rank within the group limits.")
        match = f"({labels} | length) >= {rank} and {labels}[{rank - 1}] == {literal(choice)}"
    return (
        f"'{{{{ {name} is defined and {name}.answer is mapping "
        f"and {key} in {name}.answer and {cell} is sequence and {cell} is not string "
        f"and {cell} is not mapping and {match} }}}}' == 'True'"
    )
