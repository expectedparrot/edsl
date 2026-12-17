"""Review corresponding grids within one draw or consecutive survey blocks."""

from .peer_orders import _plain_axis, _pool, _proposal


def _columns(draw):
    """Align direct blocks or the same block position in every branch."""
    arms = draw.children
    if len(arms) < 3 or not draw.id or len({a.id for a in arms}) != len(arms):
        return
    size = draw.raw.get("SubSet")
    if str(size) not in {str(n) for n in range(1, len(arms) + 1)}:
        return
    if all(a.type == "branch" and a.children for a in arms):
        if len({len(a.children) for a in arms}) != 1:
            return
        columns = zip(*(a.children for a in arms))
    else:
        columns = [arms]
    for column in columns:
        if all(a.type in ("standard", "block") and not a.children for a in column):
            yield [a.block_id for a in column]


def _matrix_bank(block, questions, kind):
    """Require the same page structure and an explicit order on every companion grid."""
    if not block or block.get("Type") == "Trash":
        return
    options = block.get("Options") or {}
    if (not isinstance(options, dict) or options.get("Looping") not in (None, "None")
            or options.get("BlockVisibility") not in (None, "Collapsed", "Expanded")):
        return
    if kind == "None":
        if not _pool(block, questions):
            return
    elif (options.get("RandomizeQuestions") not in (None, False, "false")
          or options.get("Randomization")):
        return
    keys, shape = [], []
    for item in block.get("BlockElements") or []:
        if item == {"Type": "Page Break"}:
            shape.append(None)
            continue
        if not isinstance(item, dict) or item.get("Type") != "Question" or item.get("SkipLogic"):
            return
        key = item.get("QuestionID")
        q = questions.get(key)
        if not q:
            return
        shape.append((q.get("QuestionType"), q.get("Selector"), q.get("SubSelector")))
        if q.get("QuestionType") != "Matrix":
            continue
        if (q.get("Selector") != "Likert" or q.get("SubSelector") != "SingleAnswer"
                or any(q.get(k) for k in ("DynamicAnswers", "DynamicChoices", "AnswerRandomization",
                                          "GradingData", "DefaultChoices", "Language", "ChoiceRandomization"))):
            return
        keys.append(key)
    # A trailing separator is also a block boundary.
    if shape and shape[-1] is None:
        shape.pop()
    if len(keys) >= 2:
        return keys, shape


def _aligned(block_ids, blocks, questions, layouts, evidence, kind):
    groups = [_matrix_bank(blocks.get(b), questions, kind) for b in block_ids]
    if not all(groups) or not all(shape == groups[0][1] for _, shape in groups):
        return
    banks = [keys for keys, _ in groups]
    all_ids = [k for keys in banks for k in keys]
    if len(set(all_ids)) != len(all_ids) or not layouts.keys() <= set(all_ids):
        return
    for key in all_ids:
        policy = questions[key].get("Randomization")
        if (not isinstance(policy, dict)
                or policy.keys() - {"Type", "Advanced", "EvenPresentation", "TotalRandSubset"}
                or policy.get("Advanced") is not None or policy.get("TotalRandSubset") not in ("", None)
                or policy.get("EvenPresentation", False) is not False
                or policy.get("Type") != ("Advanced" if key in layouts else kind)):
            return
    for column in zip(*banks):
        if not layouts.keys() <= set(column):
            continue
        # No inferred row may count as a witness for another missing policy.
        known = set(column) - layouts.keys()
        if not known or (kind == "All" and len(known) == 1 and len(banks[0]) < 3):
            return
        for key in layouts:
            entry = evidence[key]
            peers = set(entry["witnesses"])
            if not peers <= known or not set(entry.get("shuffled_controls", [])) <= set(all_ids):
                return
            if kind == "All" and peers != known:
                return
            if kind == "None" and len(peers) < 3:
                return
            target = questions[key]
            if target.get("DisplayLogic") or target.get("InPageDisplayLogic"):
                return
            if not (_plain_axis(target, "Choices", "ChoiceOrder")
                    and _plain_axis(target, "Answers", "AnswerOrder")):
                return
            for peer in peers:
                if any(questions[peer].get(k) != target.get(k) for k in (
                    "Choices", "ChoiceOrder", "Answers", "AnswerOrder", "Validation", "Configuration",
                    "RecodeValues", "DataVisibility",
                )):
                    return
        return [k for k in all_ids if k not in layouts]


def _write_in_orders(source, placements, layouts, evidence, questions, blocks):
    """Require matching capped grids at the start of consecutive, unshuffled blocks."""
    from .questions import checkbox_column_limits

    if len(layouts) != 1:
        return {}
    key, = layouts
    peers = evidence[key]["witnesses"]
    fixed = evidence[key]["fixed_controls"]
    if len(peers) < 2 or not fixed or source.flow.type != "root" or source.flow.raw.get("BranchLogic"):
        return {}
    parsed = {q.id: q for q in source.questions}
    target = questions[key]
    caps = checkbox_column_limits(parsed[key], target)
    if not caps or len(caps) != 1:
        return {}
    limit = next(iter(caps.values()))
    members = {key, *peers, *fixed}
    series = []
    for index, node in enumerate(source.flow.children):
        block = blocks.get(node.block_id)
        if not block:
            continue
        items = block.get("BlockElements") or []
        if not items or not isinstance(items[0], dict) or items[0].get("QuestionID") not in members:
            continue
        qid = items[0]["QuestionID"]
        raw = questions[qid]
        options = block.get("Options") or {}
        policy = raw.get("Randomization", {})
        # A second grid with a different advanced policy on a later page
        # cannot disappear from the comparison just because its shape differs.
        for entry in items[1:]:
            other = questions.get(entry.get("QuestionID"), {})
            if other.get("QuestionType") == "Matrix":
                other_policy = other.get("Randomization", {})
                if not isinstance(other_policy, dict) or other_policy.get("Type") not in (None, "None"):
                    return {}
        if (node.type not in ("standard", "block") or node.children or not node.id
                or placements.get(node.block_id) != 1 or node.raw.get("BranchLogic")
                or not isinstance(options, dict) or options.get("Looping") not in (None, "None")
                or options.get("RandomizeQuestions") not in (None, False, "false")
                or options.get("Randomization")
                or any(raw.get(k) for k in ("DefaultChoices", "GradingData", "ChoiceGroups", "RecodeValues"))
                or any(raw.get(k) != target.get(k) for k in ("Configuration", "AnswerOrder", "DataVisibility"))
                or raw.get("AnswerOrder") != list(raw["Answers"])
                or not 1 <= limit < len(raw["ChoiceOrder"]) - 1
                or checkbox_column_limits(parsed[qid], raw) != caps
                or policy.keys() - {"Type", "Advanced", "EvenPresentation", "TotalRandSubset"}
                or policy.get("Type") != ("None" if qid in fixed else "Advanced")
                or raw.get("QuestionID") != qid
                or policy.get("EvenPresentation", False) is not False
                or policy.get("TotalRandSubset") not in (None, "")
                or (qid == key and policy.get("Advanced") is not None)):
            return {}
        series.append((index, qid, node))
    if (len(series) != len(members) or {qid for _, qid, _ in series} != members
            or len({node.id for _, _, node in series}) != len(series)
            or series[-1][0] - series[0][0] + 1 != len(series)):
        return {}
    # Explicit fixed controls may flank the advanced run, never split it.
    advanced = [i for i, qid, _ in series if qid not in fixed]
    if advanced[-1] - advanced[0] + 1 != len(advanced):
        return {}
    ids = layouts[key]["choice_ids"].copy()
    return {key: dict(
        kind="pinned_write_in", flow_id=next(node.id for _, qid, node in series if qid == key),
        block_ids=[node.block_id for _, _, node in series], witnesses=peers.copy(),
        controls=fixed.copy(), column_limits=caps, choice_ids=ids,
        randomization=_proposal(ids, "pinned_write_in"),
    )}


def infer_matrix_orders(source, data, placements, layouts, evidence):
    """Require unanimous, intact peers in the same local design."""
    if not layouts or layouts.keys() != evidence.keys():
        return {}
    types = {e["kind"] for e in evidence.values()}
    questions = {e["PrimaryAttribute"]: e["Payload"] for e in data["SurveyElements"] if e["Element"] == "SQ"}
    blocks = {b.id: b.raw for b in source.blocks}
    if types == {"pinned_write_in"}:
        return _write_in_orders(source, placements, layouts, evidence, questions, blocks)
    if types == {"repeated_matrices"}:
        kind = "None"
    elif types == {"parallel_shuffled_grids"}:
        kind = "All"
    else:
        return {}
    for draw in source.flow.children:
        if draw.type != "randomizer":
            continue
        for ids in _columns(draw):
            if not all(placements.get(b) == 1 for b in ids):
                continue
            controls = _aligned(ids, blocks, questions, layouts, evidence, kind)
            if controls:
                return {
                    key: dict(flow_id=draw.id, block_ids=ids, witnesses=evidence[key]["witnesses"].copy(),
                              controls=controls, choice_ids=row["choice_ids"].copy(), randomization={"Type": kind})
                    for key, row in layouts.items()
                }
    return {}
