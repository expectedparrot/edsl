"""Review matrix order only when a single flow draw confirms the block comparison."""

from .peer_orders import _plain_axis, _pool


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


def infer_matrix_orders(source, data, placements, layouts, evidence):
    """Require a complete, unanimous set of matrix orders within one randomizer."""
    if not layouts or layouts.keys() != evidence.keys():
        return {}
    types = {e["kind"] for e in evidence.values()}
    if types == {"repeated_matrices"}:
        kind = "None"
    elif types == {"parallel_shuffled_grids"}:
        kind = "All"
    else:
        return {}
    questions = {e["PrimaryAttribute"]: e["Payload"] for e in data["SurveyElements"] if e["Element"] == "SQ"}
    blocks = {b.id: b.raw for b in source.blocks}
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
