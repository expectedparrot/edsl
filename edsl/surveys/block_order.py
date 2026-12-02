"""Validation of the sequence of whole blocks in a question-order plan."""

from .exceptions import SurveyError


def validate_block_order(plan, sequence):
    """Check the moving blocks and their allowed orders."""
    policy = plan["block_order"]
    if not isinstance(policy, dict) or set(policy) != {"blocks", "allowed_orders"}:
        raise SurveyError("block_order requires blocks and allowed_orders.")
    names = policy["blocks"]
    blocks = {block["name"]: block for block in plan["blocks"]}
    if (
        not isinstance(names, list)
        or len(names) < 2
        or not all(isinstance(name, str) and name in blocks for name in names)
        or len(set(names)) != len(names)
    ):
        raise SurveyError(
            "Whole-block order needs at least two distinct, declared blocks."
        )
    if any(
        block["method"] == "fixed" and name not in names
        for name, block in blocks.items()
    ):
        raise SurveyError("Fixed blocks must belong to the whole-block order.")
    members = [q for name in names for q in blocks[name]["questions"]]
    start = sequence.index(members[0])
    if sequence[start : start + len(members)] != members:
        raise SurveyError(
            "Whole blocks must be adjacent and listed in declared survey order, without intervening instructions or questions."
        )

    orders = policy["allowed_orders"]
    if orders is not None:
        if not isinstance(orders, list) or not orders:
            raise SurveyError(
                "allowed_orders must be a non-empty list of block orders."
            )
        for order in orders:
            if (
                not isinstance(order, list)
                or not all(isinstance(b, str) for b in order)
                or sorted(order) != sorted(names)
            ):
                raise SurveyError(
                    "Each allowed order must contain every whole block exactly once."
                )
        if len({tuple(order) for order in orders}) != len(orders):
            raise SurveyError("allowed_orders contains duplicate orders.")


def validate_order_dependencies(plan, sequence, dependencies):
    """Each prerequisite must come first in every permitted permutation."""
    blocks = {block["name"]: block for block in plan["blocks"]}
    policy = plan.get("block_order", {})
    moving = set(policy.get("blocks", []))
    orders = policy.get("allowed_orders")
    owner = {q: name for name, block in blocks.items() for q in block["questions"]}
    positions = {name: index for index, name in enumerate(sequence) if name is not None}
    for child, parents in dependencies.items():
        for parent in parents:
            first, second = owner.get(parent), owner.get(child)
            if (
                first is not None
                and first == second
                and blocks[first]["method"] == "permute"
            ):
                safe = False
            elif first != second and first in moving and second in moving:
                safe = orders is not None and all(
                    order.index(first) < order.index(second) for order in orders
                )
            else:
                safe = parent in positions and positions[parent] < positions[child]
            if not safe:
                raise SurveyError(
                    f"{child!r} depends on {parent!r}, but a permitted order can ask it first."
                )
