"""Draft listed order for a legacy scale with an empty Advanced record.

An explicit All scale provides a comparison. Neither a null layout alone
nor numbering the rows establishes how a respondent saw them.
"""

from collections import Counter
import re

from .peer_orders import _plain_axis
from .scale_shuffles import _static


def _legacy_grid(q, kind):
    if (q.get("QuestionType") != "Matrix" or q.get("Selector") != "Likert"
            or q.get("SubSelector") != "SingleAnswer" or not _static(q)
            or any(k in q for k in ("NextChoiceId", "NextAnswerId", "DataVisibility"))
            or q.get("Randomization") != {"Type": kind, "Advanced": None, "TotalRandSubset": ""}
            or q.get("AnswerDisplayLogic") or q.get("PrivateData") or q.get("ChoiceRecodeValues")
            or q.get("ScaleReversal") or q.get("RandomizeChoices")
            or not _plain_axis(q, "Choices", "ChoiceOrder")
            or not _plain_axis(q, "Answers", "AnswerOrder")):
        return False
    validation = q.get("Validation") or {}
    settings = validation.get("Settings") if isinstance(validation, dict) else None
    ids = list(map(str, q["ChoiceOrder"]))
    return (isinstance(settings, dict) and settings.get("Type") == "None"
            and not settings.keys() - {"Type", "ForceResponse", "ForceResponseType"}
            and ids == [str(i) for i in range(1, len(ids) + 1)])


def _pages(block, bank, counts):
    """An introduction followed by a scale per page, with no question draw."""
    options = block.get("Options") or {}
    if (block.get("Type") == "Trash" or not isinstance(options, dict)
            or options.get("Looping") not in (None, "None") or options.get("Randomization")
            or options.get("RandomizeQuestions") not in (None, "false", False)):
        return
    keys = []
    separated = False
    for entry in block.get("BlockElements") or []:
        if entry == {"Type": "Page Break"}:
            if separated or not keys:
                return
            separated = True
            continue
        if not isinstance(entry, dict) or entry.get("Type") != "Question" or entry.get("SkipLogic"):
            return
        key = entry.get("QuestionID")
        if key not in bank or counts[key] != 1 or (len(keys) > 1 and not separated):
            return
        keys.append(key)
        separated = False
    if len(keys) >= 2 and bank[keys[0]].get("QuestionType") == "DB" and _static(bank[keys[0]]):
        return keys[1:]


def _continuous_tags(keys, bank):
    """Require a split scale to keep its scale points and uninterrupted item tags."""
    first = bank[keys[0]]
    tags = []
    for key in keys:
        q = bank[key]
        if any(q.get(k) != first.get(k) for k in (
            "Answers", "AnswerOrder", "VariableNaming", "Configuration", "RecodeValues",
        )):
            return False
        names = q.get("ChoiceDataExportTags")
        if not isinstance(names, dict) or names.keys() != q["Choices"].keys():
            return False
        tags.extend(names[str(cid)] for cid in q["ChoiceOrder"])
    prefix = re.fullmatch(r"(.*?\D)1", tags[0]) if isinstance(tags[0], str) else None
    return bool(prefix and tags == [f"{prefix[1]}{i}" for i in range(1, len(tags) + 1)])


def infer_legacy_grid_orders(source, data, placements, layouts):
    """Keep an entire legacy battery in declared order or leave all its gaps open."""
    if not layouts or source.flow.type != "root" or source.flow.raw.get("BranchLogic"):
        return {}
    bank = {}
    for e in data["SurveyElements"]:
        if e["Element"] == "SQ":
            key, raw = e.get("PrimaryAttribute"), e["Payload"]
            if not isinstance(key, str) or key in bank or raw.get("QuestionID") != key:
                return {}
            bank[key] = raw
    if not all(k in bank and _legacy_grid(bank[k], "Advanced") for k in layouts):
        return {}
    blocks = {b.id: b.raw for b in source.blocks}
    if len(blocks) != len(source.blocks):
        return {}
    counts = Counter(e.get("QuestionID") for b in blocks.values() for e in b.get("BlockElements") or []
                     if isinstance(e, dict) and e.get("Type") == "Question")
    direct = {}
    for step in source.flow.children:
        node = step.children[0] if step.type == "branch" and len(step.children) == 1 else step
        if (node.type in ("block", "standard") and node.id and not node.children
                and not node.raw.get("BranchLogic")):
            direct[node.block_id] = node.id
    containing = {}
    for bid, block in blocks.items():
        if not placements.get(bid):
            continue
        for entry in block.get("BlockElements") or []:
            if isinstance(entry, dict) and entry.get("Type") == "Question":
                key = entry.get("QuestionID")
                if bank.get(key, {}).get("QuestionType") == "Matrix":
                    containing[key] = bid
    if not layouts.keys() < containing.keys() or len(containing) != len(layouts) + 1:
        return {}
    control, = containing.keys() - layouts.keys()
    if (not _legacy_grid(bank[control], "All")
            or any(bank[k]["Validation"] != bank[control]["Validation"] or bank[k].get("RecodeValues")
                   or bank[k]["Answers"] == bank[control]["Answers"] for k in layouts)):
        return {}
    targets = {containing[k] for k in layouts}
    if len(targets) != 1 or any(b not in direct or placements[b] != 1 for b in containing.values()):
        return {}
    bid, = targets
    other = containing[control]
    pages = _pages(blocks[bid], bank, counts)
    if not pages:
        return {}
    if len(layouts) == 1:
        # A single empty layout needs a separate explicit shuffle on the
        # next page. For a split scale, require numbered tags across pages
        # and a separate comparison block.
        if pages != [next(iter(layouts)), control] or bid != other:
            return {}
    elif (set(pages) != layouts.keys() or not _continuous_tags(pages, bank)
          or _pages(blocks[other], bank, counts) != [control]):
        return {}
    return {
        key: dict(kind="legacy_listed_order", flow_id=direct[bid], block_ids=list(dict.fromkeys([bid, other])),
                  controls=[control], scale_pages=[k for k in pages if k in layouts],
                  choice_ids=row["choice_ids"].copy(), randomization={"Type": "None"})
        for key, row in layouts.items()
    }
