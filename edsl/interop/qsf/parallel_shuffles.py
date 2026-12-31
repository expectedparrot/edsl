"""Compare sibling blocks without combining different allocation draws."""

from collections import Counter

from .choices import simple_order


def _draws(node):
    for draw in node.children:
        if draw.type == "randomizer":
            yield draw
            yield from _draws(draw)


def infer_parallel_shuffle(source, data, placements, layouts, *, question_type, profile, nested=False):
    """Only borrow a unanimous full shuffle from siblings of the same one-of-N draw."""
    if len(layouts) != 1:
        return {}
    target, = layouts
    questions = {}
    for element in data["SurveyElements"]:
        if element.get("Element") != "SQ":
            continue
        key, q = element.get("PrimaryAttribute"), element.get("Payload")
        if (not isinstance(key, str) or key in questions or not isinstance(q, dict)
                or q.get("QuestionID") != key or q.get("QuestionJS")):
            return {}
        questions[key] = q
    row = questions.get(target, {})
    if (row.get("QuestionType") != question_type
            or not simple_order(row.get("Randomization"), "Advanced")):
        return {}
    blocks = {b.id: b for b in source.blocks}
    if len(blocks) != len(source.blocks):
        return {}
    visits = Counter(e.question_id for b in source.blocks for e in b.elements if e.kind == "question")
    for draw in _draws(source.flow) if nested else source.flow.children:
        if (draw.type != "randomizer" or not draw.id or draw.raw.get("SubSet") != 1
                or draw.raw.get("EvenPresentation") is not True
                or len(draw.children) < 3):
            continue
        ids, reference = [], None
        for arm in draw.children:
            block = blocks.get(arm.block_id)
            if (arm.type not in ("block", "standard") or arm.children or not block
                    or placements.get(block.id) != 1 or not block.elements):
                break
            options = block.raw.get("Options") or {}
            if (not isinstance(options, dict) or options.keys() - {
                "BlockLocking", "RandomizeQuestions", "BlockVisibility"
            } or options.get("RandomizeQuestions") not in (None, False, "false")
                    or options.get("BlockVisibility") not in (None, "Expanded", "Collapsed")):
                break
            if any(e.kind != "question" or e.raw.get("SkipLogic") or visits[e.question_id] != 1
                   or e.question_id not in questions for e in block.elements):
                break
            key = block.elements[0].question_id
            if key != target and not simple_order(questions[key].get("Randomization"), "All"):
                break
            signature = profile([questions[e.question_id] for e in block.elements])
            if not signature or (reference and signature != reference):
                break
            ids.append(key)
            reference = signature
        if target in ids and len(set(ids)) == len(draw.children):
            return {target: dict(flow_id=draw.id, witnesses=[k for k in ids if k != target],
                                 choice_ids=layouts[target]["choice_ids"].copy(), randomization={"Type": "All"})}
    return {}
