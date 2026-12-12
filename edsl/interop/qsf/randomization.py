"""Conservative recognition of QSF randomization with native equivalents."""


def block_arm_members(node):
    """Return the ordered block placements in one arm of a one-of-N draw."""
    if node.type in ("block", "standard") and not node.children and node.block_id:
        return [node]
    if node.type != "group" or node.raw.keys() - {
        "Type",
        "FlowID",
        "Flow",
        "Description",
    }:
        return []
    blocks = []
    for child in node.children:
        if child.type in ("block", "standard") and any(
            value
            for key, value in child.raw.items()
            if key not in {"Type", "ID", "FlowID"}
        ):
            return []
        members = block_arm_members(child)
        if not members:
            return []
        blocks.extend(members)
    return blocks


def full_block_shuffle(node):
    """Only static block trees can move as units without executing flow actions."""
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


def question_draw(block):
    """Recognize an Advanced layout consisting entirely of one random pool.

    One question per page has an exact sequential native equivalent. Mixed
    fixed/random positions and other page sizes deliberately remain findings.
    """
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
    per_page = advanced.get("QuestionsPerPage")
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
    return count
