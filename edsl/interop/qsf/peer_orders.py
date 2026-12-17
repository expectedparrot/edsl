"""Evidence for fixed response orders within shuffled question groups."""

from collections import Counter, defaultdict
import json
import re

from .questions import display


def _pool(block, questions):
    """Only full shuffles of a contiguous group following fixed instructions."""
    options = block.get("Options") or {}
    if not isinstance(options, dict) or options.get("RandomizeQuestions") != "Advanced":
        return
    settings = options.get("Randomization")
    if not isinstance(settings, dict) or settings.get("EvenPresentation") not in (None, False):
        return
    layout = settings.get("Advanced")
    if not isinstance(layout, dict) or any(
        layout.get(k) for k in ("RandomSubSet", "Undisplayed", "ScaleReversal", "TotalRandSubset")
    ):
        return
    pool = layout.get("RandomizeAll")
    if not isinstance(pool, list) or len(pool) < 3 or not all(isinstance(k, str) for k in pool):
        return
    elements = list(block.get("BlockElements") or [])
    if not all(isinstance(e, dict) for e in elements):
        return
    if elements and elements[-1] == {"Type": "Page Break"}:
        elements.pop()
    if any(e.get("Type") != "Question" or e.get("SkipLogic") for e in elements):
        return
    ids = [e.get("QuestionID") for e in elements]
    if not all(isinstance(k, str) for k in ids):
        return
    prefix = ids[:-len(pool)]
    if (
        ids[-len(pool):] != pool or any(questions.get(k, {}).get("QuestionType") != "DB" for k in prefix)
        or layout.get("FixedOrder") != prefix + ["{~Randomized~}"] * len(pool)
    ):
        return
    return tuple(pool)


def _fixed(q):
    if "Randomization" not in q:
        return True
    policy = q["Randomization"]
    return (
        isinstance(policy, dict) and policy.get("Type") == "None"
        and not any(value for key, value in policy.items() if key != "Type")
    )


def _signature(q, *, scale=False):
    ignored = {"QuestionID", "DataExportTag", "QuestionText_Unsafe", "Randomization"}
    if scale:
        ignored.update(("QuestionText", "QuestionDescription", "RecodeValues"))
    return json.dumps({k: v for k, v in q.items() if k not in ignored}, sort_keys=True)


def _numbered(rows):
    first = rows[0]
    if (
        len(rows) < 5 or first.get("QuestionType") != "MC" or first.get("Selector") != "SAHR"
        or not isinstance(first.get("Choices"), dict) or len(first["Choices"]) < 5
        or len({_signature(q, scale=True) for q in rows}) != 1
    ):
        return False
    # The numbers must be visible. Option IDs and recodes alone do not
    # establish position, particularly for reverse-scored items.
    choices = first["Choices"]
    order = first.get("ChoiceOrder")
    if not isinstance(order, list) or len(order) != len(choices) or set(map(str, order)) != set(choices):
        return False
    for rank, cid in enumerate(order, 1):
        choice = choices[str(cid)]
        if not isinstance(choice, dict) or set(choice) != {"Display"}:
            return False
        text = choice["Display"]
        if not isinstance(text, str) or not re.match(rf"^{rank}\s+\S", display(text)):
            return False
    return True


def fixed_order_evidence(data, placements, targets):
    """Return witnesses only. Do not use the target's policy as evidence."""
    definitions = {}
    blocks = []
    for e in data["SurveyElements"]:
        raw = e.get("Payload")
        if e.get("Element") == "SQ" and isinstance(raw, dict):
            key = e.get("PrimaryAttribute")
            if not isinstance(key, str) or key in definitions or raw.get("QuestionID", key) != key or raw.get("QuestionJS"):
                return {}
            definitions[key] = raw
        if e.get("Element") == "BL":
            if not isinstance(raw, (dict, list)):
                return {}
            blocks.extend(raw.values() if isinstance(raw, dict) else raw)
    if not all(isinstance(b, dict) and isinstance(b.get("ID"), str) for b in blocks):
        return {}
    block_ids = [b.get("ID") for b in blocks]
    if len(set(block_ids)) != len(block_ids):
        return {}
    occurrences = Counter(
        item.get("QuestionID") for b in blocks for item in b.get("BlockElements") or []
        if isinstance(item, dict) and item.get("Type") == "Question" and isinstance(item.get("QuestionID"), str)
    )
    matrices = defaultdict(list)
    evidence = {}
    for block in blocks:
        if block.get("Type") == "Trash" or placements.get(block.get("ID")) != 1:
            continue
        pool = _pool(block, definitions)
        if not pool or any(occurrences[k] != 1 or k not in definitions for k in pool):
            continue
        rows = [definitions[k] for k in pool]
        if any(q.get(key) for q in rows for key in (
            "ChoiceDisplayLogic", "DisplayLogic", "InPageDisplayLogic", "DynamicChoices", "DynamicAnswers",
            "DynamicChoicesData", "DynamicAnswersData", "ChoiceRandomization", "AnswerRandomization",
        )):
            continue
        if all(q.get("QuestionType") == "Matrix" and q.get("Selector") == "Likert"
               and q.get("SubSelector") == "SingleAnswer" for q in rows):
            matrices[tuple(map(_signature, rows))].append(pool)
        elif targets.intersection(pool) and _numbered(rows):
            for k in sorted(targets.intersection(pool)):
                others = [j for j in pool if j != k]
                if all(_fixed(definitions[j]) for j in others):
                    evidence[k] = dict(kind="numbered_scale", witnesses=others)
    for copies in matrices.values():
        if len(copies) < 4:
            continue
        for pool in copies:
            for k in sorted(targets.intersection(pool)):
                others = [p for p in copies if p != pool]
                if all(
                    "Randomization" in definitions[j] and _fixed(definitions[j])
                    for p in copies for j in p if j != k
                ):
                    evidence[k] = dict(
                        kind="repeated_matrices", witnesses=[p[pool.index(k)] for p in others]
                    )
    return evidence


def propose_fixed_orders(data, placements, layouts):
    """Keep absent policies unresolved until an author confirms the proposal."""
    candidates = set()
    for element in data["SurveyElements"]:
        key = element.get("PrimaryAttribute")
        if element.get("Element") != "SQ" or key not in layouts or layouts[key]["randomization"] is not None:
            continue
        policy = element["Payload"]["Randomization"]
        if not policy.get("EvenPresentation") and not policy.get("ConsistentScaleReversal"):
            candidates.add(key)
    evidence = fixed_order_evidence(data, placements, candidates) if candidates else {}
    proposals = {
        key: dict(choice_ids=layouts[key]["choice_ids"].copy(), randomization={"Type": "None"})
        for key in evidence
    }
    return evidence, proposals
