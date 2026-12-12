"""Conservative recognition of QSF randomization with native equivalents."""

from collections import Counter
from dataclasses import dataclass


@dataclass
class QuestionDraw:
    qids: list[str]
    count: int
    single_page: bool = False


def selected_single_child(node):
    """Return the effective element once a one-of-one draw has been reached."""
    while (
        node.type == "randomizer"
        and len(node.children) == 1
        and node.randomizer.present == 1
        and node.randomizer.evenly is not None
        and not node.raw.keys()
        - {"Type", "FlowID", "Flow", "SubSet", "Count", "EvenPresentation"}
        and ("Count" not in node.raw or str(node.raw["Count"]).strip() == "1")
    ):
        node = node.children[0]
    return node


def ordered_flow_blocks(root):
    """Unique block placements that cannot move across one another."""
    counts = Counter()
    fixed = set()
    pending = [(root, True)]
    while pending:
        node, ordered = pending.pop()
        node = selected_single_child(node)
        if node.type in ("block", "standard"):
            counts[node.block_id] += 1
            if ordered:
                fixed.add(node.block_id)
        ordered = ordered and node.type in ("root", "group", "branch")
        pending.extend((child, ordered) for child in node.children)
    return {block for block in fixed if counts[block] == 1}


def block_arm_steps(node, blocks, allocation_scope, *, nested=False):
    """Keep the executable draws in an arm while unwrapping ordered groups."""
    child = selected_single_child(node)
    nested = nested or child is not node
    node = child
    if node.type in ("block", "standard") and not node.children:
        if nested and any(
            value
            for key, value in node.raw.items()
            if key not in {"Type", "ID", "FlowID"}
        ):
            return []
        return [node] if node.block_id in blocks else []
    if node.type == "randomizer":
        if node.raw.keys() - {
            "Type",
            "FlowID",
            "Flow",
            "SubSet",
            "Count",
            "EvenPresentation",
        }:
            return []
        if len(node.children) < 2 or not (
            full_block_shuffle(node)
            or (
                allocation_scope
                and node.randomizer.evenly is True
                and node.randomizer.present == 1
            )
        ):
            return []
    elif node.type != "group" or node.raw.keys() - {
        "Type",
        "FlowID",
        "Flow",
        "Description",
    }:
        return []
    steps = []
    for child in node.children:
        members = block_arm_steps(child, blocks, allocation_scope, nested=True)
        if not members:
            return []
        steps.extend(members)
    return [node] if node.type == "randomizer" else steps


def full_block_shuffle(node):
    """Only static block trees can move as units without executing flow actions."""
    node = selected_single_child(node)
    if node.type == "randomizer" and len(node.children) < 2:
        return False
    if node.type in ("block", "standard"):
        return not node.children
    if node.type == "randomizer":
        policy = node.randomizer
        # Even presentation balances element inclusion. A full draw includes
        # every element once, while its order remains random.
        if policy.evenly and node.raw.keys() - {
            "Type",
            "SubSet",
            "Count",
            "EvenPresentation",
            "FlowID",
            "Flow",
        }:
            return False
        if (
            policy.evenly is None
            or policy.present != len(node.children)
            or node.raw.get("BranchLogic")
        ):
            return False
    elif node.type != "group":
        return False
    return bool(node.children) and all(full_block_shuffle(c) for c in node.children)


def uses_source_order(block):
    """Recognize the default order and explicit, single-page identity layouts."""
    try:
        return question_draw(block) is None
    except ValueError:
        return False


def fully_fixed_page(block, layout):
    if str(layout.get("QuestionsPerPage")) != "0" or any(
        layout.get(key, []) != []
        for key in ("RandomizeAll", "RandomSubSet", "Undisplayed")
    ):
        return False
    if str(layout.get("TotalRandSubset", 0)) not in ("0", "1"):
        return False
    if any(
        element.kind != "question" or not element.question_id
        for element in block.elements
    ):
        return False
    qids = [element.question_id for element in block.elements]
    return bool(qids) and len(set(qids)) == len(qids) and fixed_slots(layout) == qids


def fixed_slots(layout):
    fixed = layout.get("FixedOrder")
    if isinstance(fixed, dict):
        # Exports can leave holes in the position keys after deleting an item.
        if not all(
            isinstance(key, str)
            and key.isascii()
            and key.isdecimal()
            and (key == "0" or not key.startswith("0"))
            for key in fixed
        ):
            return None
        fixed = [fixed[key] for key in sorted(fixed, key=lambda k: (len(k), k))]
    return fixed


def timed_page_draw(block, layout, raw_questions):
    """Only move authored pool members. The page boundary and timer stay fixed."""
    if not raw_questions or layout.get("RandomSubSet") or layout.get("Undisplayed"):
        return None
    if any(e.kind != "question" for e in block.elements):
        return None
    qids = [e.question_id for e in block.elements]
    pool = layout.get("RandomizeAll")
    if (
        not isinstance(pool, list)
        or not all(isinstance(q, str) for q in pool)
        or len(pool) < 2
        or len(set(pool)) != len(pool)
        or len(set(qids)) != len(qids)
        or not set(pool).issubset(qids)
    ):
        return None
    timers = [
        q for q in qids if raw_questions.get(q, {}).get("QuestionType") == "Timing"
    ]
    if len(timers) != 1 or timers[0] in pool:
        return None
    if fixed_slots(layout) != ["{~Randomized~}" if q in pool else q for q in qids]:
        return None
    visible_slots = [q for q in qids if q != timers[0]]
    first = next(i for i, q in enumerate(visible_slots) if q in pool)
    members = visible_slots[first : first + len(pool)]
    if set(members) != set(pool):
        return None
    return QuestionDraw(members, len(members), single_page=True)


def question_draw(block, raw_questions=None):
    """Recognize native sequential draws and shuffles within one timed page."""
    options = block.raw.get("Options") or {}
    if options.get("RandomizeQuestions") in (None, False, "false", "None"):
        return None
    if options.get("RandomizeQuestions") != "Advanced":
        raise ValueError("question-randomization mode requires review")
    config = options.get("Randomization")
    if not isinstance(config, dict) or set(config) - {"Advanced", "EvenPresentation"}:
        raise ValueError("unrecognized question-randomization configuration")
    if config.get("EvenPresentation", False) not in (False, "false"):
        raise ValueError("balanced question presentation requires allocation state")
    advanced = config.get("Advanced")
    fields = {
        "FixedOrder",
        "RandomizeAll",
        "RandomSubSet",
        "Undisplayed",
        "TotalRandSubset",
        "QuestionsPerPage",
    }
    if not isinstance(advanced, dict) or set(advanced) - fields:
        raise ValueError("unrecognized advanced randomization layout")
    if fully_fixed_page(block, advanced):
        return None
    per_page = advanced.get("QuestionsPerPage")
    if str(per_page) == "0":
        page_draw = timed_page_draw(block, advanced, raw_questions)
        if page_draw:
            return page_draw
    if isinstance(per_page, bool) or per_page not in (1, "1"):
        raise ValueError(
            "randomized page layout requires review; only one question per page is mapped"
        )
    qids = [e.question_id for e in block.elements if e.kind == "question"]
    if len(qids) < 2 or len(set(qids)) != len(qids):
        raise ValueError("random pool must contain at least two distinct questions")
    if advanced.get("Undisplayed"):
        raise ValueError("undisplayed questions require review")
    all_pool, subset = advanced.get("RandomizeAll", []), advanced.get(
        "RandomSubSet", []
    )
    if bool(all_pool) == bool(subset):
        raise ValueError("layout must contain exactly one random pool")
    pool = all_pool or subset
    if (
        not isinstance(pool, list)
        or not all(isinstance(qid, str) for qid in pool)
        or len(pool) != len(qids)
        or set(pool) != set(qids)
    ):
        raise ValueError("random pool must cover the entire block exactly once")
    count = len(qids)
    if subset:
        raw = advanced.get("TotalRandSubset")
        if isinstance(raw, bool) or not str(raw).isdigit():
            raise ValueError("invalid question sample size")
        count = int(raw)
        if not 1 <= count <= len(qids):
            raise ValueError("question sample size is outside the pool")
    fixed = advanced.get("FixedOrder")
    if isinstance(fixed, dict):
        fixed = list(fixed.values())
    marker = "{~SubSet~}" if subset else "{~Randomized~}"
    if not isinstance(fixed, list) or fixed != [marker] * count:
        raise ValueError("fixed positions or mixed randomization require review")
    return QuestionDraw(qids, count)
