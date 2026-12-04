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


class OrderLayout:
    """Where each question sits in a question-order plan.

    Answers questions about every order the plan permits without listing them:
    a question is either in the fixed start, the fixed end, a block that moves
    as a unit, or a block whose questions are shuffled.
    """

    def __init__(self, plan, sequence):
        self.blocks = {block["name"]: block for block in plan["blocks"]}
        policy = plan.get("block_order") or {}
        self.moving = list(policy.get("blocks", []))
        self.orders = policy.get("allowed_orders")
        self.owner = {
            q: name for name, block in self.blocks.items() for q in block["questions"]
        }
        self.positions = {
            name: index for index, name in enumerate(sequence) if name is not None
        }
        region = [
            self.positions[q]
            for name in self.moving
            for q in self.blocks[name]["questions"]
            if q in self.positions
        ]
        self.region = (min(region), max(region)) if region else None

    def _shuffled(self, question):
        block = self.owner.get(question)
        return block is not None and self.blocks[block]["method"] == "permute"

    def _place(self, question):
        """The moving block holding a question, or START/END around the region."""
        block = self.owner.get(question)
        if block in self.moving:
            return block
        if self.region is None or self.positions[question] < self.region[0]:
            return "START"
        return "END"

    def always_before(self, parent, child):
        """Whether every permitted order asks ``parent`` before ``child``."""
        first, second = self.owner.get(parent), self.owner.get(child)
        if first is not None and first == second and self._shuffled(parent):
            return False
        if first != second and first in self.moving and second in self.moving:
            return self.orders is not None and all(
                order.index(first) < order.index(second) for order in self.orders
            )
        return (
            parent in self.positions
            and child in self.positions
            and self.positions[parent] < self.positions[child]
        )

    def same_questions_between(self, source, target):
        """Whether a jump from source to target passes over the same questions,
        in the same direction, in every permitted order."""
        if self._shuffled(source) or self._shuffled(target):
            return False
        start, end = self._place(source), self._place(target)
        if start == end:
            return True
        if self.orders is None:
            return start == "START" and end == "END"
        between = None
        for order in self.orders:
            sequence = ["START", *order, "END"]
            i, j = sequence.index(start), sequence.index(end)
            if i > j:
                return False
            passed = frozenset(sequence[i + 1 : j])
            if between is not None and passed != between:
                return False
            between = passed
        return True


def validate_order_dependencies(plan, sequence, dependencies):
    """Each prerequisite must come first in every permitted permutation."""
    layout = OrderLayout(plan, sequence)
    for child, parents in dependencies.items():
        for parent in parents:
            if not layout.always_before(parent, child):
                raise SurveyError(
                    f"{child!r} depends on {parent!r}, but a permitted order can ask it first."
                )


def skips_only_itself(rule):
    """A skip rule: decided before its question, and passes over nothing else."""
    return rule.before_rule and rule.next_q == rule.current_q + 1


def validate_order_rules(plan, sequence, rule_collection, names):
    """Check that each skip, stop and jump rule means the same in every order.

    A rule's condition must read only questions asked before the rule's own
    question in every permitted order. A jump must pass over the same questions
    in every permitted order. A stop needs nothing more.
    """
    from .base import EndOfSurvey

    layout = OrderLayout(plan, sequence)
    for rule in rule_collection.non_default_rules:
        question = names[rule.current_q]
        for index in rule.named_questions_by_index:
            read = names[index]
            if read == question or layout.always_before(read, question):
                continue
            if skips_only_itself(rule):
                raise SurveyError(
                    f"{question!r} is skipped based on {read!r}, but a permitted "
                    f"order can ask {question!r} first."
                )
            raise SurveyError(
                f"The rule on {question!r} reads {read!r}, but a permitted order "
                f"can ask {question!r} first."
            )
        if (
            skips_only_itself(rule)
            or rule.next_q == EndOfSurvey
            or not isinstance(rule.next_q, int)
            or rule.next_q >= len(names)
        ):
            continue
        target = names[rule.next_q]
        if not layout.same_questions_between(question, target):
            raise SurveyError(
                f"{question!r} jumps to {target!r}, but the questions between "
                "them differ across permitted orders."
            )


def arrange(plan, names, shuffled, block_order):
    """Lay out one respondent's question order.

    ``shuffled`` maps each internally shuffled block to its members in the
    order shown; ``block_order`` lists the moving blocks in the order shown.
    Questions missing from ``names`` (left out by sampling) are left out here.
    """
    order = list(names)
    positions = {name: index for index, name in enumerate(order)}
    chunks = {}
    for block in plan["blocks"]:
        members = [q for q in block["questions"] if q in positions]
        chunk = list(members)
        if block["method"] == "permute":
            chunk = [q for q in shuffled.get(block["name"], members) if q in positions]
            for original, shown in zip(members, chunk):
                order[positions[original]] = shown
        chunks[block["name"]] = chunk
    policy = plan.get("block_order")
    if policy and block_order:
        start = min(
            positions[q] for name in policy["blocks"] for q in chunks[name]
        )
        region = [q for name in block_order for q in chunks[name]]
        order[start : start + len(region)] = region
    return order
