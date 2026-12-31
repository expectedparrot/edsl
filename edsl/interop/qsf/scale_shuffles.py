"""Draft a missing grid shuffle from the other scales in a fully shuffled battery."""

from collections import Counter

from .peer_orders import _fixed, _plain, _plain_axis
from .randomization import full_block_shuffle, position_list


def _static(q):
    return _plain(q) and not any(q.get(k) for k in (
        "QuestionJS", "DefaultChoices", "GradingData", "ChoiceGroups", "AnswerGroups"
    ))


def _scale_items(keys, bank, options, intro):
    """Check every live statement against the original slots, including sparse maps."""
    if len(keys) < 3 or options.get("RandomizeQuestions") != "Advanced":
        return False
    config = options.get("Randomization")
    if (not isinstance(config, dict) or config.keys() - {"EvenPresentation", "Advanced"}
            or config.get("EvenPresentation", False) is not False):
        return False
    layout = config.get("Advanced")
    if (not isinstance(layout, dict) or layout.keys() - {
        "RandomizeAll", "FixedOrder", "RandomSubSet", "Undisplayed", "TotalRandSubset", "QuestionsPerPage"
    } or str(layout.get("QuestionsPerPage")) != "0" or layout.get("RandomSubSet")
            or layout.get("Undisplayed") or str(layout.get("TotalRandSubset", 0)) != "0"):
        return False
    pool = position_list(layout.get("RandomizeAll"))
    slots = position_list(layout.get("FixedOrder"))
    if (not isinstance(pool, list) or not all(isinstance(k, str) for k in pool)
            or sorted(pool) != sorted(keys) or slots != [intro] + ["{~Randomized~}"] * len(keys)):
        return False
    axis = None
    for key in keys:
        q = bank[key]
        if (q.get("QuestionType") != "MC" or q.get("Selector") != "SAHR"
                or q.get("SubSelector") != "TX" or not _fixed(q)):
            return False
        labels = _plain_axis(q, "Choices", "ChoiceOrder")
        if not labels or len(labels) < 3:
            return False
        ids = [cid for cid, _ in labels]
        if axis is not None and ids != axis:
            return False
        axis = ids
    return True


def _battery(draw, blocks, bank, counts, target):
    peers = {}
    grid = None
    for arm in draw.children:
        block = blocks[arm.block_id]
        options = block.get("Options") or {}
        if (block.get("Type") == "Trash" or not isinstance(options, dict)
                or options.get("Looping") not in (None, "None")):
            return
        items = block.get("BlockElements") or []
        if not all(isinstance(e, dict) and e.get("Type") == "Question" and not e.get("SkipLogic") for e in items):
            return
        keys = [e.get("QuestionID") for e in items]
        if not keys or any(k not in bank or counts[k] != 1 or not _static(bank[k]) for k in keys):
            return
        intro = keys.pop(0) if bank[keys[0]].get("QuestionType") == "DB" else None
        if keys == [target]:
            if options.get("RandomizeQuestions") not in (False, "false", None) or options.get("Randomization"):
                return
            grid = arm.block_id
        elif intro and _scale_items(keys, bank, options, intro):
            peers[arm.block_id] = keys
        else:
            return
    if grid and len(peers) >= 2:
        return grid, peers


def infer_scale_shuffle(source, data, placements, layouts):
    """The sibling blocks supply item-order evidence, never row positions."""
    if len(layouts) != 1:
        return {}
    target, = layouts
    bank = {}
    for entry in data["SurveyElements"]:
        if entry["Element"] != "SQ":
            continue
        key = entry.get("PrimaryAttribute")
        raw = entry["Payload"]
        if not isinstance(key, str) or key in bank or key != raw.get("QuestionID", key):
            return {}
        bank[key] = raw
        policy = raw.get("Randomization")
        if key != target and isinstance(policy, dict) and (
                policy.get("ConsistentScaleReversal") or policy.get("Type") == "ScaleReversal"):
            return {}
    q = bank.get(target, {})
    if (q.get("QuestionType") != "Matrix" or q.get("Selector") not in ("Bipolar", "Likert")
            or q.get("SubSelector") not in (None, "SingleAnswer")
            or len(layouts[target]["choice_ids"]) < 3 or not _plain_axis(q, "Choices", "ChoiceOrder")
            or not _plain_axis(q, "Answers", "AnswerOrder")):
        return {}
    policy = q["Randomization"]
    if policy.get("EvenPresentation", False) is not False or type(policy.get("ConsistentScaleReversal", False)) is not bool:
        return {}
    proposed = {"Type": "All"}
    if policy.get("ConsistentScaleReversal"):
        proposed["ConsistentScaleReversal"] = True
    blocks = {b.id: b.raw for b in source.blocks}
    if len(blocks) != len(source.blocks):
        return {}
    counts = Counter(e.get("QuestionID") for b in blocks.values() for e in b.get("BlockElements") or []
                     if isinstance(e, dict) and e.get("Type") == "Question")
    pending = list(source.flow.children)
    while pending:
        draw = pending.pop()
        if (draw.type != "randomizer" or not draw.id or draw.raw.get("BranchLogic")
                or draw.randomizer.present != len(draw.children)):
            continue
        pending.extend(draw.children)
        if not full_block_shuffle(draw):
            continue
        ids = [arm.block_id for arm in draw.children]
        if (len(ids) < 3 or len(set(ids)) != len(ids)
                or any(k not in blocks or placements.get(k) != 1 for k in ids)
                or not all(arm.type in ("standard", "block") for arm in draw.children)):
            continue
        result = _battery(draw, blocks, bank, counts, target)
        if result:
            grid, peers = result
            return {target: dict(flow_id=draw.id, block_id=grid, item_pools=peers,
                                 choice_ids=layouts[target]["choice_ids"].copy(), randomization=proposed)}
    return {}
