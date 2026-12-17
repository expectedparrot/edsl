"""Validation of the sequence of whole blocks in a question-order plan."""

from .exceptions import SurveyError


class _Edge:
    """The fixed questions before or after an order's region.

    Not a string, so it can never equal a block name.
    """

    def __init__(self, label):
        self.label = label

    def __repr__(self):
        return self.label


START = _Edge("START")
END = _Edge("END")


def block_orders(plan):
    """The plan's block orders, each {"name", "blocks", "allowed_orders"}."""
    return plan.get("block_order") or []


def sampled_block_orders(plan):
    """Orders that can leave whole blocks out of an interview."""
    return [
        p
        for p in block_orders(plan)
        if p.get("sample_size", len(p["blocks"])) < len(p["blocks"])
    ]


def validate_block_order(plan, sequence):
    """Check each block order, and that any two orders nest or stay apart."""
    orders = plan["block_order"]
    if not isinstance(orders, list) or not orders:
        raise SurveyError("block_order must be a non-empty list of block orders.")
    blocks = {block["name"]: block for block in plan["blocks"]}
    order_of = {}
    regions = {}
    for policy in orders:
        if not isinstance(policy, dict) or set(policy) - {"sample_size"} != {
            "name",
            "blocks",
            "allowed_orders",
        }:
            raise SurveyError("Each block order needs name, blocks and allowed_orders.")
        order_name = policy["name"]
        if not isinstance(order_name, str) or not order_name.strip():
            raise SurveyError("Block order names must be non-empty strings.")
        if order_name in regions:
            raise SurveyError(f"Two block orders are named {order_name!r}.")
        names = policy["blocks"]
        if (
            not isinstance(names, list)
            or len(names) < 2
            or not all(isinstance(name, str) and name in blocks for name in names)
            or len(set(names)) != len(names)
        ):
            raise SurveyError(
                f"Block order {order_name!r} needs at least two distinct, declared blocks."
            )
        if "sample_size" in policy:
            count = policy["sample_size"]
            if type(count) is not int or not 1 <= count <= len(names):
                raise SurveyError(
                    "sample_size must be an integer from one through the block count."
                )
            if policy["allowed_orders"] is not None:
                raise SurveyError(
                    "Sampling whole blocks requires an unrestricted block order."
                )
        claimed = set()
        for name in names:
            overlap = claimed.intersection(blocks[name]["questions"])
            if overlap:
                raise SurveyError(
                    f"The blocks of order {order_name!r} must be disjoint; repeated "
                    f"members: {sorted(overlap)}."
                )
            claimed.update(blocks[name]["questions"])
        for name in names:
            if name in order_of:
                raise SurveyError(
                    f"Block {name!r} is already in order {order_of[name]!r}."
                )
            order_of[name] = order_name
        members = [q for name in names for q in blocks[name]["questions"]]
        start = sequence.index(members[0])
        if sequence[start : start + len(members)] != members:
            raise SurveyError(
                f"The blocks of order {order_name!r} must be adjacent and listed in "
                "declared survey order, without intervening instructions or questions."
            )
        regions[order_name] = set(members)

        allowed = policy["allowed_orders"]
        if allowed is not None:
            if not isinstance(allowed, list) or not allowed:
                raise SurveyError(
                    "allowed_orders must be a non-empty list of block orders."
                )
            for order in allowed:
                if (
                    not isinstance(order, list)
                    or not all(isinstance(b, str) for b in order)
                    or sorted(order) != sorted(names)
                ):
                    raise SurveyError(
                        "Each allowed order must contain every whole block exactly once."
                    )
            if len({tuple(order) for order in allowed}) != len(allowed):
                raise SurveyError("allowed_orders contains duplicate orders.")

    if any(
        block["method"] == "fixed" and name not in order_of
        for name, block in blocks.items()
    ):
        raise SurveyError("Fixed blocks must belong to a block order.")

    # Two orders either stay apart, or one sits inside a single block of the other.
    def inside(order, other):
        return any(
            regions[order["name"]] <= set(blocks[name]["questions"])
            for name in other["blocks"]
        )

    for index, first in enumerate(orders):
        for second in orders[index + 1 :]:
            if not regions[first["name"]] & regions[second["name"]]:
                continue
            if inside(first, second) or inside(second, first):
                continue
            raise SurveyError(
                f"Order {second['name']!r} must sit inside one block of order "
                f"{first['name']!r}, or apart from it."
            )


class OrderLayout:
    """Where each question sits in a question-order plan.

    Answers questions about every order the plan permits without listing them.
    Block orders nest: an inner order moves blocks around within one block of
    an outer order. Blocks whose questions are shuffled sit anywhere inside.
    """

    def __init__(self, plan, sequence):
        self.blocks = {block["name"]: block for block in plan["blocks"]}
        self.orders = block_orders(plan)
        self.positions = {
            name: index for index, name in enumerate(sequence) if name is not None
        }
        self.members = {
            name: set(block["questions"]) for name, block in self.blocks.items()
        }
        self.sampled_blocks = [
            self.members[name]
            for p in sampled_block_orders(plan)
            for name in p["blocks"]
        ]
        self.shuffled = {
            q for name, block in self.blocks.items() if block["method"] == "permute"
            for q in self.members[name]
        }
        self.block_by_question = {
            policy["name"]: {
                q: name for name in policy["blocks"] for q in self.members[name]
            }
            for policy in self.orders
        }
        self.regions = {}
        for policy in self.orders:
            spots = [
                self.positions[q]
                for name in policy["blocks"]
                for q in self.blocks[name]["questions"]
                if q in self.positions
            ]
            self.regions[policy["name"]] = (min(spots), max(spots)) if spots else None

    def nested_orders(self):
        """Map each inner order to its immediate enclosing order and block."""
        parents = {}
        # In a validated plan, intersecting orders nest inside one block.
        # The smallest enclosing region is the direct parent, regardless
        # of the sequence in which the orders were declared.
        for child, members in self.block_by_question.items():
            containers = [
                name for name, other in self.block_by_question.items()
                if members.keys() < other.keys()
            ]
            if containers:
                parent = min(containers, key=lambda name: len(self.block_by_question[name]))
                parents[child] = {
                    "parent_order": parent,
                    "parent_block": self.block_by_question[parent][next(iter(members))],
                }
        return parents

    def _shuffled(self, question):
        return question in self.shuffled

    def _block_in(self, policy, question):
        return self.block_by_question[policy["name"]].get(question)

    def _place(self, policy, question):
        """The order's block holding a question, or the START/END edge around it."""
        block = self._block_in(policy, question)
        if block is not None:
            return block
        region = self.regions[policy["name"]]
        if region is None or self.positions[question] < region[0]:
            return START
        return END

    def always_before(self, parent, child, *, allow_omission=False):
        """Require the parent to precede the child, optionally only when present."""
        if parent not in self.positions or child not in self.positions:
            return False
        if not allow_omission and any(
            parent in members and child not in members
            for members in self.sampled_blocks
        ):
            return False
        # Only one order can put the two in different blocks: any order inside
        # it sits within a single one of its blocks.
        for policy in self.orders:
            first = self._block_in(policy, parent)
            second = self._block_in(policy, child)
            if first is not None and second is not None and first != second:
                allowed = policy["allowed_orders"]
                return allowed is not None and all(
                    order.index(first) < order.index(second) for order in allowed
                )
        if parent in self.shuffled and any(
            block["method"] == "permute"
            and parent in self.members[name]
            and child in self.members[name]
            for name, block in self.blocks.items()
        ):
            return False
        return self.positions[parent] < self.positions[child]

    def same_questions_between(self, source, target, *, block_exit=False, block_entry=False):
        """Whether a jump from source to target passes over the same questions,
        in the same direction, in every permitted order."""
        if (self._shuffled(source) and not block_exit) or (self._shuffled(target) and not block_entry):
            return False
        for policy in self.orders:
            start, end = self._place(policy, source), self._place(policy, target)
            if start == end:
                continue
            allowed = policy["allowed_orders"]
            if allowed is None:
                if (start, end) != (START, END):
                    return False
                continue
            between = None
            for order in allowed:
                sequence = [START, *order, END]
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


def _guarded_answer(rule, name):
    """Every read must supply a literal fallback for a missing answer.

    Match the complete interpolation in the rule AST. A single guarded
    occurrence cannot excuse another unguarded read, even in quoted text.
    """
    import ast

    guarded = set()
    for node in ast.walk(rule.ast_tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and "{{" in node.value:
            return False
        # Python parses {{ x.answer if x else 'None' }} as two nested sets.
        if not isinstance(node, ast.Set) or len(node.elts) != 1:
            continue
        inner = node.elts[0]
        if not isinstance(inner, ast.Set) or len(inner.elts) != 1:
            continue
        expr = inner.elts[0]
        if (
            isinstance(expr, ast.IfExp) and isinstance(expr.orelse, ast.Constant)
            and isinstance(expr.test, ast.Name) and expr.test.id == name
            and isinstance(expr.body, ast.Attribute) and expr.body.attr == "answer"
            and isinstance(expr.body.value, ast.Name) and expr.body.value.id == name
        ):
            guarded.update((expr.test, expr.body.value))
    return bool(guarded) and all(
        node in guarded for node in ast.walk(rule.ast_tree)
        if isinstance(node, ast.Name) and node.id == name
    )


def validate_order_rules(plan, sequence, rule_collection, names):
    """Check that each skip, stop and jump rule means the same in every order.

    A rule's condition must read only questions asked before the rule's own
    question in every permitted order, except explicitly guarded prior_answers
    that resolve as absent in other orders. A jump must pass over the same questions
    in every permitted order. A stop needs nothing more.
    """
    from .base import EndOfSurvey

    layout = OrderLayout(plan, sequence)
    shuffled = [b["questions"] for b in plan["blocks"] if b["method"] == "permute"]
    for rule in rule_collection.non_default_rules:
        question = names[rule.current_q]
        exit_members = next((members for members in shuffled if members[-1] == question), ())
        if rule.block_exit and (not exit_members or rule.before_rule):
            raise SurveyError(f"Block exit rule on {question!r} must follow a shuffled block.")
        if rule.before_rule and rule.current_q in rule.named_questions_by_index:
            raise SurveyError(f"A before-rule on {question!r} reads its own answer before delivery.")
        for index in rule.named_questions_by_index:
            read = names[index]
            if read == question or (rule.block_exit and read in exit_members) or layout.always_before(read, question):
                continue
            if skips_only_itself(rule) and read in rule.prior_answers and _guarded_answer(rule, read):
                continue
            if (
                skips_only_itself(rule) and layout.sampled_blocks
                and layout.always_before(read, question, allow_omission=True)
                and _guarded_answer(rule, read)
            ):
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
        if any(
            target in members and question not in members
            for members in layout.sampled_blocks
        ):
            raise SurveyError(
                f"Jump target {target!r} can be omitted by block sampling."
            )
        if any(target in members[1:] for members in shuffled):
            raise SurveyError(f"{question!r} jumps to {target!r}, which jumps into the middle of a shuffled block.")
        entry = any(target == members[0] and question not in members for members in shuffled)
        if not layout.same_questions_between(question, target, block_exit=rule.block_exit, block_entry=entry):
            raise SurveyError(
                f"{question!r} jumps to {target!r}, but the questions between "
                "them differ across permitted orders."
            )


def arrange(plan, names, shuffled, drawn):
    """Lay out one respondent's question order.

    ``shuffled`` maps each internally shuffled block to its members in the
    order shown; ``drawn`` maps each block order's name to its blocks in the
    order shown. Inner orders are laid out first, so an outer order moves each
    of its blocks with the inner arrangement already inside. Questions missing
    from ``names`` (left out by sampling) are left out here.
    """
    order = list(names)
    present = set(order)
    members_of = {block["name"]: block["questions"] for block in plan["blocks"]}
    for block in plan["blocks"]:
        if block["method"] != "permute":
            continue
        members = [q for q in block["questions"] if q in present]
        if "follow_order_of" in block:
            source = block["follow_order_of"]
            paired = dict(zip(members_of[source], block["questions"], strict=True))
            chunk = [paired[q] for q in shuffled.get(source, members_of[source]) if paired[q] in present]
        else:
            chunk = [q for q in shuffled.get(block["name"], members) if q in present]
        spots = sorted(order.index(q) for q in members)
        for spot, shown in zip(spots, chunk):
            order[spot] = shown

    def size(policy):
        return sum(len(members_of[name]) for name in policy["blocks"])

    for policy in sorted(block_orders(plan), key=size):
        sequence = (drawn or {}).get(policy["name"])
        if not sequence:
            continue
        spot = {q: index for index, q in enumerate(order)}
        chunks = {}
        for name in policy["blocks"]:
            indices = [spot[q] for q in members_of[name] if q in spot]
            chunks[name] = order[min(indices) : max(indices) + 1] if indices else []
        start = min(
            spot[q] for name in policy["blocks"] for q in members_of[name] if q in spot
        )
        region = [q for name in sequence for q in chunks[name]]
        width = sum(len(chunk) for chunk in chunks.values())
        order[start : start + width] = region
    return order
