"""Conservative recognition of QSF randomization with native equivalents."""

from collections import Counter
from dataclasses import dataclass, replace

from ...surveys.qsf_parser import BlockElement


@dataclass
class QuestionDraw:
    qids: list[str]
    count: int
    single_page: bool = False
    balanced: bool = False
    fixed_page_slots: bool = False
    other_pool: list[str] | None = None
    sample_page: int | None = None
    by_placement: bool = False
    timer_slot: str | None = None
    inactive_timer: dict | None = None
    sample_runs: list[tuple[int, int]] | None = None
    dependent_pages: dict | None = None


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


def empty_flow_draw(node):
    """A declared draw of zero from zero has no executable steps."""
    return (
        node.type == "randomizer"
        and not node.children
        and node.raw.get("Flow", []) == []
        and node.randomizer.present == 0
        and node.randomizer.evenly is not None
        and node.raw.keys()
        <= {"Type", "FlowID", "Flow", "SubSet", "Count", "EvenPresentation"}
        and ("Count" not in node.raw or str(node.raw["Count"]).strip() == "0")
    )


def without_empty_draw_steps(node):
    """Drop no-ops from sequences and full permutations, never from a sample."""
    if not node.children:
        return node
    children = [without_empty_draw_steps(child) for child in node.children]
    full = (
        node.type == "randomizer"
        and node.randomizer.present == len(children)
        and node.randomizer.evenly is not None
        and node.raw.keys()
        <= {"Type", "FlowID", "Flow", "SubSet", "Count", "EvenPresentation"}
        and str(node.raw.get("Count", len(children))).strip() == str(len(children))
    )
    if full or node.type in ("root", "group", "branch"):
        children = [
            c for c in children if not empty_flow_draw(selected_single_child(c))
        ]
    if full and len(children) != len(node.children):
        # Deleting an empty step from every permutation gives each order of
        # the remaining steps equal weight. Only change the execution copy.
        raw = dict(node.raw, Flow=[child.raw for child in children])
        for key in ("Count", "SubSet"):
            if key in raw:
                raw[key] = len(children)
        return replace(
            node, children=children, raw=raw,
            randomizer=replace(node.randomizer, present=len(children)),
        )
    if len(children) == len(node.children) and all(
        current is original for current, original in zip(children, node.children)
    ):
        return node
    return replace(node, children=children)


def ordered_flow_blocks(root, *, include_repeated=False):
    """Blocks whose placements cannot move across one another."""
    counts = Counter()
    movable = set()
    pending = [(root, True)]
    while pending:
        node, ordered = pending.pop()
        node = selected_single_child(node)
        if node.type in ("block", "standard"):
            counts[node.block_id] += 1
            if not ordered:
                movable.add(node.block_id)
        ordered = ordered and node.type in ("root", "group", "branch")
        pending.extend((child, ordered) for child in node.children)
    return {
        block for block, count in counts.items()
        if block not in movable and (include_repeated or count == 1)
    }


def preceding_flow_blocks(root, *, by_visit=False):
    """Find earlier blocks, or individual (block ID, flow ID) visits.

    A block reused by several arms is ambiguous as an answer source.
    Its distinct visits can still provide evidence of message exposure.
    """
    placements = Counter()
    preceding = {}

    def visit(node, earlier):
        if node.type in ("block", "standard", "branch"):
            placement = (node.block_id, node.id)
            if placement in preceding:
                preceding[placement].intersection_update(earlier)
            else:
                preceding[placement] = earlier.copy()
        if node.type in ("block", "standard"):
            key = placement if by_visit else node.block_id
            placements[key] += 1
            return {key}

        completed = set()
        sequential = node.type in ("root", "group", "branch")
        for child in node.children:
            # The randomizer can reorder its children, but it still completes
            # before the next sibling in an enclosing ordered group.
            before_child = earlier | completed if sequential else earlier
            completed.update(visit(child, before_child))
        return completed

    visit(root, set())
    unique = {block for block, count in placements.items() if count == 1}
    return {placement: earlier & unique for placement, earlier in preceding.items()}


def distinct_draw_visits(node):
    """Each moved placement needs its own crosswalk and draw receipt."""
    placements = set()
    pending = [node]
    while pending:
        child = pending.pop()
        if child.type in ("block", "standard", "randomizer", "end_survey"):
            if child.id in placements:
                return False
            placements.add(child.id)
        pending.extend(child.children)
    return True

def block_arm_steps(node, blocks, allocation_scope, *, nested=False, branch_draw=None):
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
        # Keep each draw as a complete executable step. A sample occupies a
        # single position in its parent, even when its own pages vary by visit.
        # Only a partial balanced draw needs a ledger for membership.
        count = node.randomizer.present
        if (
            len(node.children) < 2
            or type(count) is not int
            or not 1 <= count <= len(node.children)
            or node.randomizer.evenly is None
            or (node.randomizer.evenly and count < len(node.children) and not allocation_scope)
            or (1 < count < len(node.children) and not distinct_draw_visits(node))
            or ("Count" in node.raw and str(node.raw["Count"]).strip() != str(count))
        ):
            return []
    elif node.type != "group" or node.raw.keys() - {
        "Type",
        "FlowID",
        "Flow",
        "Description",
    }:
        return []
    # Validate conditional alternatives recursively. The executable node keeps
    # its source branches so eligibility is checked when that draw is reached.
    branches = (
        branch_draw(node)
        if branch_draw and node.type == "randomizer" and node.randomizer.present == 1
        else None
    )
    children = branches[0].children if branches else node.children
    steps = []
    for child in children:
        members = block_arm_steps(
            child, blocks, allocation_scope, nested=True, branch_draw=branch_draw
        )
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
    """Can the compiler serve the block elements in their current order?"""
    try:
        resolved, draw = question_layout(block)
        return draw is None and resolved.elements == block.elements
    except ValueError:
        return False


def fixed_block_layout(block, layout):
    """Materialize a complete advanced layout whose pools have only one outcome."""
    slots = position_list(layout.get("FixedOrder"))
    per_page = str(layout.get("QuestionsPerPage"))
    if (
        not isinstance(slots, list)
        or not slots
        or not per_page.isascii()
        or not per_page.isdecimal()
        or layout.get("Undisplayed", []) != []
        or str(layout.get("TotalRandSubset", 0)) not in ("0", "1")
    ):
        return None
    for key, marker in (
        ("RandomizeAll", "{~Randomized~}"),
        ("RandomSubSet", "{~SubSet~}"),
    ):
        pool = position_list(layout.get(key, []))
        if (
            not isinstance(pool, list)
            or len(pool) > 1
            or slots.count(marker) != len(pool)
            or (pool and not isinstance(pool[0], str))
            or (
                key == "RandomSubSet"
                and pool
                and str(layout.get("TotalRandSubset")) != "1"
            )
        ):
            return None
        if pool:
            slots = [pool[0] if qid == marker else qid for qid in slots]

    resolved = materialize_slots(block, slots, int(per_page))
    if resolved is None:
        return None
    options = {**block.raw["Options"], "RandomizeQuestions": False}
    return replace(resolved, raw={**block.raw, "Options": options})


def materialize_slots(block, slots, page_size):
    """Build the advanced layout's execution copy, retaining the source for reporting."""
    if any(e.kind not in ("question", "page_break") for e in block.elements):
        return None
    by_id = {e.question_id: e for e in block.elements if e.kind == "question"}
    if (
        not all(isinstance(qid, str) and qid for qid in slots)
        or len(by_id) != sum(e.kind == "question" for e in block.elements)
        or len(slots) != len(by_id)
        or set(slots) != by_id.keys()
    ):
        return None

    # Advanced randomization overrides the block's manual page breaks and skip
    # logic. Only this execution copy changes; the report retains the source.
    elements = []
    for index, qid in enumerate(slots):
        if page_size and index and index % page_size == 0:
            elements.append(
                BlockElement(
                    kind="page_break", question_id=None, raw={"Type": "Page Break"}
                )
            )
        element = by_id[qid]
        if element.raw.get("SkipLogic"):
            element = replace(
                element, raw={k: v for k, v in element.raw.items() if k != "SkipLogic"}
            )
        elements.append(element)
    return replace(block, elements=elements)


def position_list(fixed):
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


def dependent_shuffle_pages(block, layout, raw, order, members):
    """Recover a submitted dependency at an explicit break outside a full shuffle."""
    from .logic import boolean_expression

    if (str(layout.get("QuestionsPerPage")) != "0" or not all(isinstance(k, str) for k in order)
            or len(set(order)) != len(order)):
        return None
    breaks = [i for i, e in enumerate(block.elements) if e.kind == "page_break"]
    if len(breaks) != 1 or any(
        e.kind not in ("question", "page_break")
        for e in block.elements
    ):
        return None
    split = breaks[0]
    ids = [e.question_id for e in block.elements if e.kind == "question"]
    before, after = ids[:split], ids[split:]
    if not before or not after or len(set(ids)) != len(ids) or any(
        qid not in raw or not isinstance(raw[qid].get("QuestionText", ""), str)
        or raw[qid].get("QuestionType") in ("Timing", "Meta")
        or raw[qid].get("InPageDisplayLogic") or raw[qid].get("SkipLogic")
        or raw[qid].get("QuestionJS") for qid in ids
    ):
        return None
    pool = set(members)
    if ids == order and pool <= set(after):
        # Fixed controllers precede every candidate. A response pipe requires
        # submission before the page can be rendered in any permutation.
        import re

        sources = {
            source for qid in after
            for source in re.findall(r"\$\{q://(QID\d+)/(?:ChoiceGroup/SelectedChoices(?:TextEntry)?|ChoiceTextEntryValue(?:/\d+)?)\}",
                                     raw[qid].get("QuestionText") or "")
            if source in before
        }
        if sources and not any(raw[qid].get("DisplayLogic") for qid in ids):
            return {"before": before, "after": after, "answer_sources": sorted(sources)}
    if not pool <= set(before) or len(after) != 1 or order not in (ids, before):
        return None
    # Some exports add a final warning after saving the slots. Require the
    # warning to quote the same source question that gates its visibility.
    alert = raw[after[0]]
    if alert.get("QuestionType") != "DB" or alert.get("Selector") != "TB":
        return None

    def controller(test):
        source = test.get("QuestionID")
        if (isinstance(source, str) and source in pool and test.get("LogicType") == "Question"
                and test.get("Operator") in ("Selected", "NotSelected")
                and raw[source].get("QuestionType") == "MC"
                and not raw[source].get("DisplayLogic")
                and "${q://" + source + "/QuestionText}" in (alert.get("QuestionText") or "")):
            return source

    source = boolean_expression(alert.get("DisplayLogic"), controller, combine=lambda *_: None)
    if source:
        return {"before": before, "after": after, "display_source": source,
                "appended_message": order == before}


def single_page_draw(block, layout, raw_questions):
    """Only move authored pool members. The page boundary and timer stay fixed."""
    if not raw_questions or layout.get("Undisplayed"):
        return None
    all_pool, subset = layout.get("RandomizeAll"), layout.get("RandomSubSet")
    if bool(all_pool) == bool(subset):
        return None
    qids = [e.question_id for e in block.elements if e.kind == "question"]
    pool = position_list(all_pool or subset)
    slots = position_list(layout.get("FixedOrder"))
    size = str(layout.get("QuestionsPerPage"))
    if not size.isascii() or not size.isdecimal() or not isinstance(slots, list):
        return None
    try:
        page_size = int(size)
    except ValueError:
        return None
    if page_size and (page_size == 1 or len(slots) > page_size):
        return None
    marker = "{~SubSet~}" if subset else "{~Randomized~}"
    if (
        not isinstance(pool, list)
        or not all(isinstance(q, str) for q in pool)
        or len(pool) < 2
        or len(set(pool)) != len(pool)
        or not set(pool).issubset(qids)
    ):
        return None
    count = slots.count(marker)
    if subset:
        if not 1 <= count <= len(pool) or str(layout.get("TotalRandSubset")) != str(
            count
        ):
            return None
        # A timed page needs a visible prompt for every possible subset.
        if count < len(pool) and any(
            raw_questions.get(q, {}).get(key)
            for q in pool
            for key in ("DisplayLogic", "InPageDisplayLogic")
        ):
            return None
    elif count != len(pool):
        return None
    timers = [
        q for q in qids if raw_questions.get(q, {}).get("QuestionType") == "Timing"
    ]
    # Multiple fixed timers can share a visit. bind_timers checks the
    # controls and source keys together after the page order is installed.
    if len(timers) > 1 and set(timers).intersection(pool):
        return None
    # Keep every eligible question in the bank, including the unselected ones.
    # Fixed items take their positions from FixedOrder, including the hidden timer.
    members = [q for q in qids if q in pool]
    # Extra candidates share the last sample slot until the respondent draws.
    last = len(slots) - 1 - slots[::-1].index(marker)
    slots = slots[:last] + [marker] * (len(pool) - count) + slots[last:]
    shuffled = iter(members)
    order = [next(shuffled) if slot == marker else slot for slot in slots]
    # A timer appended after the order was saved may be absent from the
    # slots. On a single page its binding is unambiguous. Still require
    # exact coverage of every other item and never add a hidden timer.
    if (
        not page_size and not subset and len(timers) == 1
        and timers[0] == qids[-1] and timers[0] not in order
        and all(e.kind == "question" for e in block.elements)
    ):
        order.append(timers[0])
    if not subset and not timers and not layout.get("Undisplayed"):
        pages = dependent_shuffle_pages(block, layout, raw_questions, order, members)
        if pages:
            # The advanced layout still overrides source skips. Introduce
            # only the boundary required by the submitted answer dependency.
            resolved = materialize_slots(block, pages["before"] + pages["after"], 0)
            if resolved:
                split = len(pages["before"])
                elements = list(resolved.elements)
                elements.insert(split, BlockElement(kind="page_break", question_id=None, raw={"Type": "Page Break"}))
                return replace(resolved, elements=elements), QuestionDraw(
                    members, count, fixed_page_slots=True, dependent_pages=pages,
                )
    resolved = materialize_slots(block, order, 0)
    if resolved is None:
        return None
    if timers and timers[0] in pool:
        # Every source permutation shows the timer on this same page. Removing
        # it leaves a uniform permutation of the visible prompts only if the
        # pool never moves the timer across a fixed prompt.
        first_slot = slots.index(marker)
        if (
            count != len(pool)
            or slots[first_slot : first_slot + count] != [marker] * count
        ):
            return None
        members.remove(timers[0])
        count -= 1
        if count == 1:
            options = {**resolved.raw["Options"], "RandomizeQuestions": False}
            return replace(resolved, raw={**resolved.raw, "Options": options}), None
    visible = [q for q in order if q not in timers]
    first = visible.index(members[0])
    if visible[first : first + len(members)] != members:
        # A complete permutation may have fixed prompts between the slots.
        # A partial sample would shrink the page and move those prompts.
        if count != len(members):
            return None
        return resolved, QuestionDraw(members, count, fixed_page_slots=True)
    return resolved, QuestionDraw(members, count, single_page=True)


def balanced_question_sample(block, layout, raw_questions):
    """Reserve several IDs, then filter a full permutation of the bank."""
    slots = position_list(layout.get("FixedOrder"))
    size = str(layout.get("QuestionsPerPage"))
    if not isinstance(slots, list) or slots.count("{~SubSet~}") < 2:
        return None
    # A skipped candidate must never push a fixed item onto a new page.
    # Use the single-page coverage checks for a bank of singleton pages too.
    singleton_pages = size == "1" and slots == ["{~SubSet~}"] * len(slots)
    if singleton_pages:
        layout = {**layout, "QuestionsPerPage": 0}
    result = single_page_draw(block, layout, raw_questions)
    if not result:
        return None
    page, draw = result
    if not draw or not 1 < draw.count < len(draw.qids) or any(
        "|" in qid or not qid.strip()
        or raw_questions.get(qid, {}).get("QuestionType") in (None, "Timing", "Meta")
        for qid in draw.qids
    ):
        return None
    if singleton_pages:
        page = materialize_slots(block, draw.qids, 1)
    return page, replace(draw, balanced=True, single_page=not singleton_pages)


def positioned_sample(block, layout, raw_questions, *, balanced):
    """Expand a single sample slot after determining the source page boundaries."""
    slots = position_list(layout.get("FixedOrder"))
    size = str(layout.get("QuestionsPerPage"))
    marker = "{~SubSet~}"
    if (
        not isinstance(slots, list)
        or slots.count(marker) != 1
        or str(layout.get("TotalRandSubset")) != "1"
        or not size.isascii() or not size.isdecimal()
    ):
        return None
    try:
        size = int(size)
    except ValueError:
        return None
    shuffle = None
    if layout.get("RandomizeAll"):
        # Keep the full permutation independent of the one sampled slot.
        # Materialize the shuffled positions in source order for the page
        # builder. Only these positions may move in the saved survey.
        pool = position_list(layout["RandomizeAll"])
        token = "{~Randomized~}"
        if (
            not raw_questions or not isinstance(pool, list) or len(pool) < 2
            or not all(isinstance(q, str) for q in pool)
            or len(set(pool)) != len(pool) or slots.count(token) != len(pool)
            or any(
                raw_questions.get(q, {}).get("QuestionType") in (None, "Timing", "Meta")
                or raw_questions[q].get("DisplayLogic")
                or raw_questions[q].get("InPageDisplayLogic")
                for q in pool
            )
        ):
            return None
        shuffle = [e.question_id for e in block.elements if e.question_id in pool]
        if len(shuffle) != len(pool):
            return None
        members = iter(shuffle)
        slots = [next(members) if slot == token else slot for slot in slots]
        layout = {**layout, "FixedOrder": slots, "RandomizeAll": []}
        size = size or len(slots)
    elif not 0 < size < len(slots):
        return None
    # Reuse the single-page bank checks, including exact source coverage,
    # excluded questions and conditional candidates. Each candidate occupies
    # the same display slot, regardless of its position in the saved bank.
    result = single_page_draw(block, {**layout, "QuestionsPerPage": 0}, raw_questions)
    if not result:
        return None
    resolved, draw = result
    if draw is None or any(
        raw_questions.get(qid, {}).get("QuestionType") in (None, "Timing", "Meta")
        for qid in draw.qids
    ):
        return None
    slot = slots.index(marker)
    sample_page = slot // size
    elements = list(resolved.elements)
    # Insert from the end so that earlier indices remain valid.
    for start in reversed(range(size, len(slots), size)):
        index = start + (len(draw.qids) - 1 if start > slot else 0)
        elements.insert(index, BlockElement(
            kind="page_break", question_id=None, raw={"Type": "Page Break"}
        ))
    return replace(resolved, elements=elements), replace(
        draw, single_page=False, sample_page=sample_page, balanced=balanced, other_pool=shuffle
    )


def positioned_page_draw(block, layout, raw_questions, fixed_eligibility=()):
    """Fill the authored random slots before cutting the layout into pages."""
    if not raw_questions or layout.get("Undisplayed") or layout.get("RandomSubSet"):
        return None
    slots = position_list(layout.get("FixedOrder"))
    pool = position_list(layout.get("RandomizeAll"))
    size = str(layout.get("QuestionsPerPage"))
    if (
        not isinstance(slots, list)
        or not isinstance(pool, list)
        or not size.isascii()
        or not size.isdecimal()
    ):
        return None
    try:
        size = int(size)
    except ValueError:
        return None
    marker = "{~Randomized~}"
    if not 0 < size < len(slots) or len(pool) < 2 or slots.count(marker) != len(pool):
        return None
    if not all(isinstance(q, str) for q in pool) or len(set(pool)) != len(pool):
        return None
    qids = [e.question_id for e in block.elements if e.kind == "question"]
    if len(pool) == len(qids) and size == 1:
        return None  # ordinary one-question pages travel with their questions
    timers = [q for q in qids if raw_questions.get(q, {}).get("QuestionType") == "Timing"]
    moving = next((q for q in timers if q in pool), None)
    if moving:
        # A passive timer occupies one of the authored slots. It must never
        # compete with a second timer or become a page by itself.
        from .timing import controls

        if len(timers) != 1 or size < 2 or len(slots) % size == 1:
            return None
        element = next(e for e in block.elements if e.question_id == moving)
        timer = controls(raw_questions[moving], element)
        if raw_questions[moving].get("DisplayLogic") or any(timer.get(key) for key in (
            "show_timer", "min_seconds", "auto_advance_seconds", "end_if_submit_before_seconds",
        )):
            return None
    if any(
        raw_questions.get(q, {}).get("QuestionType") in (None, "Meta")
        or (raw_questions[q].get("DisplayLogic") and q not in fixed_eligibility)
        or raw_questions[q].get("InPageDisplayLogic")
        for q in pool
    ):
        return None
    members = [qid for qid in qids if qid in pool]
    if len(members) != len(pool):
        return None
    drawn = iter(members)
    order = [next(drawn) if slot == marker else slot for slot in slots]
    resolved = materialize_slots(block, order, size)
    if resolved is None:
        return None
    return resolved, QuestionDraw(members, len(members), fixed_page_slots=True, timer_slot=moving)


def full_question_pools(block, layout, raw_questions):
    """Resolve disjoint advanced pools when every candidate has a slot."""
    if not raw_questions or layout.get("Undisplayed"):
        return None
    slots = position_list(layout.get("FixedOrder"))
    size = str(layout.get("QuestionsPerPage"))
    if not isinstance(slots, list) or not size.isascii() or not size.isdecimal():
        return None
    try:
        page_size = int(size)
    except ValueError:
        return None
    qids = [e.question_id for e in block.elements if e.kind == "question"]
    pools = []
    order = slots.copy()
    for key, marker in (
        ("RandomizeAll", "{~Randomized~}"),
        ("RandomSubSet", "{~SubSet~}"),
    ):
        pool = position_list(layout.get(key, []))
        if (
            not isinstance(pool, list)
            or not all(isinstance(q, str) and q in qids for q in pool)
            or len(set(pool)) != len(pool)
            or slots.count(marker) != len(pool)
        ):
            return None
        if key == "RandomSubSet" and str(layout.get("TotalRandSubset", 0)) != str(len(pool)):
            return None
        if not pool:
            continue
        members = [q for q in qids if q in pool]
        if len(members) != len(pool):
            return None
        if len(members) > 1:
            if any(
                raw_questions.get(q, {}).get("QuestionType") in (None, "Timing", "Meta")
                or raw_questions[q].get("DisplayLogic")
                or raw_questions[q].get("InPageDisplayLogic")
                for q in members
            ):
                return None
            pools.append(members)
        drawn = iter(members)
        order = [next(drawn) if slot == marker else slot for slot in order]
    if not pools:
        return None
    # materialize_slots checks exact block coverage, including duplicate IDs
    # across the two pools or a pool and a fixed question.
    resolved = materialize_slots(block, order, page_size)
    if resolved is None:
        return None
    return resolved, QuestionDraw(
        pools[0], len(pools[0]), fixed_page_slots=True,
        other_pool=pools[1] if len(pools) == 2 else None,
    )


def compact_question_layout(block, mode, layout):
    """Expand the two basic block settings into their advanced slot equivalents."""
    qids = [e.question_id for e in block.elements if e.kind == "question"]
    subset = mode == "RandomWithOnlyX"
    fields = {"QuestionsPerPage", "FixedOrder"}
    if subset:
        fields.add("TotalRandSubset")
    if (
        not qids
        or not isinstance(layout, dict)
        or layout.keys() - fields
        or (len(set(qids)) != len(qids) and (
            subset or str(layout.get("QuestionsPerPage")) != "0"
        ))
    ):
        raise ValueError("unrecognized basic question-randomization layout")
    # Basic mode always draws from the current block. The editor can retain
    # an old Advanced tab's list of question IDs, including removed IDs.
    saved = position_list(layout.get("FixedOrder", []))
    if not isinstance(saved, list) or not all(isinstance(q, str) and q.startswith("QID") for q in saved):
        raise ValueError("unrecognized stored question order in basic randomization")
    count = len(qids)
    if subset:
        value = str(layout.get("TotalRandSubset"))
        if not value.isascii() or not value.isdecimal() or not 1 <= int(value) <= count:
            raise ValueError("question sample size is outside the pool")
        count = int(value)
    pool, slot = ("RandomSubSet", "{~SubSet~}") if subset else ("RandomizeAll", "{~Randomized~}")
    return {
        "QuestionsPerPage": layout.get("QuestionsPerPage"),
        "TotalRandSubset": count if subset else 0,
        "FixedOrder": [slot] * count,
        pool: qids,
    }


def matching_sample_tail(block, raw, peers, slots, subset):
    """Check a fixed final question against a complete parallel sample page."""
    marker = "{~SubSet~}"
    ids = [e.question_id for e in block.elements]
    target = ids[-1]

    def suffix(order, candidates):
        start = order.index(marker)
        keys = ("QuestionType", "Selector", "SubSelector", "Choices", "ChoiceOrder", "Validation")
        return order[start:], [
            tuple(raw[k].get(field) for field in keys) for k in candidates + order[start + 1:]
        ]

    def definition(qid):
        return {k: v for k, v in raw[qid].items() if k not in ("QuestionID", "DataExportTag")}

    if (
        len(subset) < 2 or slots.count(marker) != 1
        or sorted([k for k in slots if k != marker] + subset) != sorted(ids[:-1])
        or raw[target].get("QuestionType") != "MC" or not raw[target].get("QuestionText")
        or any(raw[target].get(k) for k in (
            "DisplayLogic", "InPageDisplayLogic", "DynamicChoices", "SkipLogic", "QuestionJS"
        ))
    ):
        return None
    expected, types = suffix(slots + [target], subset)
    if len(expected) < 3:
        return None
    witness = None
    for peer in peers:
        if peer.id == block.id or any(e.kind != "question" for e in peer.elements):
            continue
        other = [e.question_id for e in peer.elements]
        if not other or not all(q in raw for q in other) or definition(other[-1]) != definition(target):
            continue
        options = peer.raw.get("Options") or {}
        config = options.get("Randomization") if isinstance(options, dict) else None
        layout = config.get("Advanced") if isinstance(config, dict) else None
        if (
            not isinstance(layout, dict) or options.get("RandomizeQuestions") != "Advanced"
            or layout.get("Undisplayed") or layout.get("RandomizeAll")
            or str(layout.get("QuestionsPerPage")) != "0"
            or config.get("EvenPresentation") not in (True, "true")
            or str(layout.get("TotalRandSubset")) != "1"
        ):
            continue
        order = position_list(layout.get("FixedOrder"))
        pool = position_list(layout.get("RandomSubSet"))
        if (
            not isinstance(order, list) or not isinstance(pool, list)
            or not all(isinstance(k, str) for k in order + pool)
            or len(set(other)) != len(other) or order.count(marker) != 1
            or len(pool) != len(subset)
            or sorted([q for q in order if q != marker] + pool) != sorted(other)
        ):
            continue
        positions, kinds = suffix(order, pool)
        if len(positions) != len(expected) or types != kinds or positions[-1] != other[-1]:
            return None
        witness = peer.id
    return witness


def copied_fixed_slot(block, peers, raw, slots, pool, old, new):
    """Match a copied block against its original layout and saved draft prompts."""
    ids = [e.question_id for e in block.elements]
    marker = "{~Randomized~}"
    if (len(pool) < 2 or len(slots) != len(ids) or slots.count(marker) != len(ids) - 1
            or old not in slots or old not in raw or set(pool) != set(ids) - {new}):
        return
    for peer in peers:
        if peer.id == block.id or len(peer.elements) != len(ids):
            continue
        ref = [e.question_id for e in peer.elements]
        if (ref[ids.index(new)] != old or len(set(ref)) != len(ids) or set(ids).intersection(ref)
                or any(e.kind != "question" or e.raw.get("SkipLogic") for e in peer.elements)):
            continue
        options = peer.raw.get("Options") or {}
        config = options.get("Randomization") if isinstance(options, dict) else None
        layout = config.get("Advanced") if isinstance(config, dict) else None
        if (not isinstance(layout, dict) or options.get("RandomizeQuestions") != "Advanced"
                or str(layout.get("QuestionsPerPage")) != "1" or layout.get("Undisplayed")
                or layout.get("RandomSubSet") or str(layout.get("TotalRandSubset") or 0) != "0"
                or position_list(layout.get("FixedOrder")) != slots
                or position_list(layout.get("RandomizeAll")) != [ref[ids.index(k)] for k in pool]):
            continue
        # Only the order is inferred. Keep the copy's live wording, choice
        # keys, validation, recodes and answer references.
        if all(
            raw.get(a, {}).get("QuestionType") == raw[b].get("QuestionType") == "MC"
            and raw[a].get("QuestionText")
            and raw[a]["QuestionText"] == raw[b].get("QuestionText_Unsafe")
            and all(raw[a].get(k) == raw[b].get(k) for k in (
                "Selector", "SubSelector", "ChoiceOrder", "Validation", "RecodeValues",
            ))
            for a, b in zip(ref, ids)
        ) and len({raw[a]["QuestionText"] for a in ref}) == len(ids):
            return peer.id


def edited_question_layout(block, layout, raw, reserved, peers):
    """Recover stale fixed slots without reallocating a subset.

    Return a copy and evidence for the import report. The normal layout
    compiler must still prove page coverage and eligibility.
    """
    if (
        reserved is None or not raw or not block.elements
        or any(e.kind != "question" or e.raw.get("SkipLogic") for e in block.elements)
        or str(layout.get("QuestionsPerPage")) not in ("0", "1")
        or layout.get("Undisplayed")
    ):
        return layout, None
    ids = [e.question_id for e in block.elements]
    slots, pool, subset = (
        position_list(layout.get(k, [])) for k in ("FixedOrder", "RandomizeAll", "RandomSubSet")
    )
    if (not all(isinstance(a, list) for a in (slots, pool, subset))
            or not all(isinstance(x, str) and x for x in slots + pool + subset + ids)
            or len(set(ids)) != len(ids) or not all(q in raw for q in ids)):
        return layout, None
    marker = "{~Randomized~}"
    fixed = [s for s in slots if s not in (marker, "{~SubSet~}")]
    listed = fixed + pool + subset
    # Edited layouts sometimes retain empty subset placeholders alongside
    # a complete permutation. Require positive evidence for every live slot.
    empty_slots = slots.count("{~SubSet~}")
    if (
        empty_slots and layout.get("RandomSubSet") == []
        and (layout.get("TotalRandSubset") in (None, "", "0")
             or type(layout.get("TotalRandSubset")) is int and layout["TotalRandSubset"] == 0)
        and str(layout.get("QuestionsPerPage")) == "0"
        and len(pool) >= 2 and slots.count(marker) == len(pool)
        and len(listed) == len(ids) and set(listed) == set(ids)
    ):
        return {**layout, "FixedOrder": [s for s in slots if s != "{~SubSet~}"]}, {
            "empty_subset_slots": empty_slots,
        }
    if (
        not pool and subset and str(layout.get("TotalRandSubset")) == "1"
        and block.raw["Options"]["Randomization"].get("EvenPresentation") in (True, "true")
        and not slots.count(marker)
        and str(layout.get("QuestionsPerPage")) == "0"
        and (witness := matching_sample_tail(block, raw, peers, slots, subset))
    ):
        return {**layout, "FixedOrder": [*slots, ids[-1]]}, {
            "appended_sample_tail": ids[-1], "witness_block": witness,
        }
    # With one surviving alternative, a draw of one is deterministic.
    # Do not transfer this inference to a larger pool or change its quota.
    if (
        len(ids) == 1 and slots == ["{~SubSet~}"] and len(subset) == 2
        and not pool and subset.count(ids[0]) == 1
        and str(layout.get("TotalRandSubset")) == "1"
    ):
        old, = set(subset) - set(ids)
        if old not in reserved and old.startswith("QID") and old[3:].isascii() and old[3:].isdigit():
            return {**layout, "RandomSubSet": ids}, {"removed_subset_id": old}
    if (
        len(set(listed)) != len(listed) or slots.count(marker) != len(pool)
        or slots.count("{~SubSet~}") != len(subset)
        or str(layout.get("TotalRandSubset") or 0) != str(len(subset))
    ):
        return layout, None

    missing = set(ids) - set(listed)
    stale = set(listed) - set(ids)
    if (
        len(stale) == len(missing) == 1 and stale <= reserved and not subset
        and str(layout.get("QuestionsPerPage")) == "1"
    ):
        old, = stale
        new, = missing
        witness = copied_fixed_slot(block, peers, raw, slots, pool, old, new)
        if witness:
            return {**layout, "FixedOrder": [new if s == old else s for s in slots]}, {
                "copied_fixed_id": old, "replacement_id": new, "witness_block": witness,
            }
    if stale & reserved or len(stale) > 1 or len(missing) > 1:
        return layout, None
    if stale:
        old, = stale
        if not (old.startswith("QID") and old[3:].isascii() and old[3:].isdigit()):
            return layout, None
        if not missing and old in fixed:
            # The fixed item is absent from every retained block. On a
            # single page or one item per page it cannot split a group.
            return {**layout, "FixedOrder": [s for s in slots if s != old]}, {
                "removed_fixed_id": old,
            }
        if missing and not fixed and not subset and old in raw and old in pool:
            # All slots are equivalent. A unique, same-tag replacement in
            # the block identifies a deleted member without guessing position.
            new, = missing
            tag = raw[old].get("DataExportTag")
            if (
                isinstance(tag, str) and tag.strip()
                and raw[new].get("DataExportTag") == tag
                and raw[new].get("QuestionType") == raw[old].get("QuestionType")
                and sum(q.get("DataExportTag") == tag for q in raw.values()) == 2
            ):
                return {**layout, "RandomizeAll": ids}, {
                    "trashed_pool_id": old, "replacement_id": new, "export_tag": tag,
                }
        return layout, None

    # A trailing question may have been added after saving the layout.
    # Only infer its slot when a parallel block shows the very same prompt
    # in that position and the rest of the slot layout matches by index.
    if (
        missing != {ids[-1]} or subset or len(pool) < 2
        or str(layout["QuestionsPerPage"]) != "0"
        or raw[ids[-1]].get("QuestionType") != "MC"
        or not raw[ids[-1]].get("QuestionText")
        or any(raw[ids[-1]].get(k) for k in ("DisplayLogic", "InPageDisplayLogic", "DynamicChoices"))
    ):
        return layout, None
    witness = matching_fixed_tail(block, raw, peers, slots, pool)
    if witness:
        return {**layout, "FixedOrder": [*slots, ids[-1]]}, {
            "appended_fixed_id": ids[-1], "witness_block": witness,
        }
    return layout, None


def matching_fixed_tail(block, raw, peers, slots, pool):
    """Require agreement across matching one-page permutations."""
    ids = [e.question_id for e in block.elements]
    signature = ("QuestionType", "Selector", "SubSelector", "QuestionText", "Choices", "ChoiceOrder")
    tail = raw[ids[-1]]
    witness = None
    for peer in peers:
        if peer.id == block.id or len(peer.elements) != len(ids):
            continue
        options = peer.raw.get("Options") or {}
        config = options.get("Randomization") if isinstance(options, dict) else None
        layout = config.get("Advanced") if isinstance(config, dict) else None
        if (
            not isinstance(layout, dict) or options.get("RandomizeQuestions") != "Advanced"
            or str(layout.get("QuestionsPerPage")) != "0" or layout.get("Undisplayed")
            or layout.get("RandomSubSet") or any(e.kind != "question" for e in peer.elements)
        ):
            continue
        other = [e.question_id for e in peer.elements]
        if len(set(other)) != len(ids) or not all(q in raw for q in other):
            continue
        if any(tail.get(key) != raw[other[-1]].get(key) for key in signature):
            continue
        mapping = dict(zip(ids, other))
        if any(raw[q].get("QuestionType") != raw[mapping[q]].get("QuestionType") for q in ids):
            continue
        positions = position_list(layout.get("FixedOrder"))
        candidates = position_list(layout.get("RandomizeAll"))
        if not isinstance(positions, list) or not isinstance(candidates, list):
            continue
        if len(positions) != len(ids):
            # Other incomplete copies cannot establish a position.
            if other[-1] in positions or other[-1] in candidates:
                return None
            continue
        if (positions != [mapping.get(s, s) for s in slots] + [other[-1]]
                or not all(isinstance(c, str) for c in candidates)
                or sorted(candidates) != sorted(mapping[q] for q in pool)):
            return None
        witness = peer.id
    return witness


def live_question_slots(block, layout, reserved_ids):
    """Restrict a single contiguous permutation to its surviving members."""
    if (
        reserved_ids is None or str(layout.get("QuestionsPerPage")) != "0"
        or layout.get("Undisplayed") or layout.get("RandomSubSet")
        or layout.get("TotalRandSubset") not in (None, "", 0, "0")
        or any(e.kind != "question" for e in block.elements)
    ):
        return layout
    pool = position_list(layout.get("RandomizeAll"))
    slots = position_list(layout.get("FixedOrder"))
    if not isinstance(pool, list) or not isinstance(slots, list):
        return layout
    marker = "{~Randomized~}"
    ids = [e.question_id for e in block.elements]
    count = slots.count(marker)
    if (
        len(slots) <= len(ids) or not pool or count < len(pool)
        or not all(isinstance(x, str) and x for x in slots + pool)
        or len(set(pool)) != len(pool)
    ):
        return layout
    start = slots.index(marker)
    fixed = [s for s in slots if s != marker]
    live = [qid for qid in pool if qid in ids]
    removed = set(pool) - set(live)
    if (
        slots[start:start + count] != [marker] * count
        or len(live) < 2 or set(ids) != set(live + fixed)
        or len(live) + len(fixed) != len(ids) or len(set(ids)) != len(ids)
        or removed & reserved_ids
        or any(not (qid.startswith("QID") and qid[3:].isascii() and qid[3:].isdigit())
               for qid in removed)
    ):
        return layout
    return {
        **layout, "RandomizeAll": live,
        "FixedOrder": slots[:start] + [marker] * len(live) + slots[start + count:],
    }


def _exclude_hidden_slots(block, layout, raw_questions):
    """Remove explicit Excluded Items from the execution copy only."""
    hidden = position_list(layout["Undisplayed"])
    if not isinstance(hidden, list) or not all(isinstance(q, str) and q for q in hidden):
        raise ValueError("invalid undisplayed question IDs")
    excluded = set(hidden)
    ids = [e.question_id for e in block.elements if e.kind == "question"]
    if (
        len(excluded) != len(hidden) or len(set(ids)) != len(ids)
        or not excluded < set(ids)
        or not raw_questions or not excluded <= raw_questions.keys()
    ):
        raise ValueError("undisplayed questions must be distinct members of this block")
    # A page control needs a placement or a diagnostic in its own report.
    # Never silently drop it, or infer an appended clock from a hidden ID.
    if any(raw_questions[q].get("QuestionType") in ("Timing", "Meta") for q in excluded):
        raise ValueError("undisplayed page controls require placement review")
    for key in ("FixedOrder", "RandomizeAll", "RandomSubSet"):
        slots = position_list(layout.get(key, []))
        if not isinstance(slots, list) or any(
            not isinstance(q, str) or q in excluded for q in slots
        ):
            raise ValueError("undisplayed questions cannot occupy a visible slot")
    elements = [e for e in block.elements if e.question_id not in excluded]
    # The ordinary layout checks still require coverage of all live members.
    return replace(block, elements=elements), {**layout, "Undisplayed": []}


def question_layout(block, raw_questions=None, *, allow_balanced=False, reserved_ids=None, fixed_eligibility=()):
    """Return the execution block and any native draw needed for its question order."""
    options = block.raw.get("Options") or {}
    if options.get("RandomizeQuestions") in (None, False, "false", "None"):
        return block, None
    mode = options.get("RandomizeQuestions")
    if mode not in ("Advanced", "RandomWithOnlyX", "RandomWithXPerPage"):
        raise ValueError("question-randomization mode requires review")
    config = options.get("Randomization")
    if not isinstance(config, dict) or set(config) - {"Advanced", "EvenPresentation"}:
        raise ValueError("unrecognized question-randomization configuration")
    evenly = config.get("EvenPresentation", False)
    advanced = config.get("Advanced")
    if mode != "Advanced":
        advanced = compact_question_layout(block, mode, advanced)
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
    if (mode == "RandomWithOnlyX" and evenly in (False, "false")
            and advanced["TotalRandSubset"] == 1 and len(advanced["RandomSubSet"]) > 1
            and str(advanced.get("QuestionsPerPage")) in ("0", "1") and raw_questions):
        # Basic mode samples all current entries, including a passive clock.
        # If the clock wins, no visible page exists. Keeping its interval
        # in the draw also preserves the probability of every other item.
        candidates = advanced["RandomSubSet"]
        clocks = [k for k in candidates if raw_questions.get(k, {}).get("QuestionType") == "Timing"]
        if len(clocks) == 1 and all(
            e.kind == "question" and not e.raw.get("SkipLogic")
            and raw_questions.get(e.question_id, {}).get("QuestionType") not in (None, "Meta")
            and not any(raw_questions[e.question_id].get(field) for field in
                        ("DisplayLogic", "InPageDisplayLogic", "SkipLogic", "QuestionJS"))
            for e in block.elements
        ):
            from .timing import controls

            source = next(e for e in block.elements if e.question_id == clocks[0])
            timer = controls(raw_questions[clocks[0]], source)
            if not any(timer.get(k) for k in ("show_timer", "min_seconds", "auto_advance_seconds")):
                return block, QuestionDraw(candidates, 1, single_page=True, inactive_timer=timer)
    if mode == "RandomWithXPerPage" and evenly in (False, "false"):
        pool = advanced["RandomizeAll"]
        if len(set(pool)) != len(pool):
            # The same definition may occupy multiple slots. A full shuffle
            # on one page needs an independent answer for every placement.
            # Never infer which answer a dependent question should reuse.
            if not raw_questions or any(
                e.kind != "question" or e.raw.get("SkipLogic")
                or e.question_id not in raw_questions
                or raw_questions[e.question_id].get("QuestionType") in ("Timing", "Meta")
                or any(raw_questions[e.question_id].get(k) for k in (
                    "DisplayLogic", "InPageDisplayLogic", "SkipLogic", "QuestionJS",
                ))
                for e in block.elements
            ):
                raise ValueError("repeated shuffle slots require independent questions")
            return block, QuestionDraw(pool, len(pool), single_page=True, by_placement=True)
    if mode == "Advanced":
        if advanced.get("Undisplayed"):
            block, advanced = _exclude_hidden_slots(block, advanced, raw_questions)
        advanced = live_question_slots(block, advanced, reserved_ids)
    balanced = evenly is True or evenly == "true"
    # With exactly one subset slot the entire bank yields a single visible
    # question. A page size of one therefore also fits the balanced page
    # allocator. Keep ordinary one-question pages on the native sampler.
    if (
        position_list(advanced.get("FixedOrder")) == ["{~SubSet~}"]
        and advanced.get("RandomSubSet")
        and str(advanced.get("TotalRandSubset")) == "1"
        and (
            advanced.get("QuestionsPerPage") is None
            or (balanced and str(advanced.get("QuestionsPerPage")) == "1")
        )
    ):
        advanced = {**advanced, "QuestionsPerPage": 0}
    if balanced or evenly in (False, "false"):
        resolved = fixed_block_layout(block, advanced)
        if resolved is not None:
            return resolved, None
        if mode == "Advanced" and (not balanced or allow_balanced) and advanced.get("RandomSubSet"):
            positioned = positioned_sample(block, advanced, raw_questions, balanced=balanced)
            if positioned:
                return positioned
        # Even presentation balances membership, not slot positions. With
        # every candidate included there is no allocation decision to make.
        if mode == "Advanced" and (
            balanced or (advanced.get("RandomizeAll") and advanced.get("RandomSubSet"))
        ):
            full = full_question_pools(block, advanced, raw_questions)
            if full is not None:
                return full
    if balanced and allow_balanced and advanced.get("RandomSubSet"):
        reservation = balanced_question_sample(block, advanced, raw_questions)
        if reservation:
            return reservation
        from .balanced_slots import balanced_slots
        expanded = balanced_slots(block, advanced, raw_questions)
        if expanded:
            return expanded
    if evenly not in (False, "false"):
        if (
            allow_balanced
            and balanced
            and advanced.get("RandomSubSet")
            and str(advanced.get("TotalRandSubset")) == "1"
        ):
            page_draw = single_page_draw(block, advanced, raw_questions)
            if page_draw:
                page, draw = page_draw
                return page, replace(draw, balanced=True)
        raise ValueError(
            "balanced question presentation requires a supported layout and allocation_scope"
        )
    per_page = advanced.get("QuestionsPerPage")
    page_draw = single_page_draw(block, advanced, raw_questions)
    if page_draw:
        return page_draw
    # A uniform subset can fill every slot, including on several pages.
    # Keep the standalone one-question-per-page sampler for whole blocks.
    if (
        mode == "Advanced" and advanced.get("RandomSubSet")
        and not advanced.get("RandomizeAll")
        and per_page not in (1, "1")
    ):
        full = full_question_pools(block, advanced, raw_questions)
        if full is not None:
            return full
    positioned = positioned_page_draw(block, advanced, raw_questions, fixed_eligibility)
    if positioned:
        return positioned
    if isinstance(per_page, bool) or per_page not in (1, "1"):
        raise ValueError(
            "randomized page layout requires review; only one question per page is mapped"
        )
    qids = [e.question_id for e in block.elements if e.kind == "question"]
    if len(qids) < 2 or len(set(qids)) != len(qids):
        raise ValueError("random pool must contain at least two distinct questions")
    if advanced.get("Undisplayed"):
        raise ValueError("undisplayed questions require review")
    all_pool = position_list(advanced.get("RandomizeAll", []))
    subset = position_list(advanced.get("RandomSubSet", []))
    if all_pool is None or subset is None:
        raise ValueError("unrecognized question pool positions")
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
    fixed = position_list(advanced.get("FixedOrder"))
    marker = "{~SubSet~}" if subset else "{~Randomized~}"
    # Qualtrics can retain surplus placeholders after questions are deleted.
    # Here the complete block is one RandomizeAll pool with one item per
    # page. With no fixed positions, surplus placeholders cannot move a
    # boundary or introduce another candidate. Keep subset sizes exact.
    if (
        all_pool and isinstance(fixed, list) and len(fixed) > count
        and all(slot == marker for slot in fixed)
    ):
        fixed = fixed[:count]
    if not isinstance(fixed, list) or fixed != [marker] * count:
        raise ValueError("fixed positions or mixed randomization require review")
    return block, QuestionDraw(qids, count)
