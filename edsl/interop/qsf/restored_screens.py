"""Review a deleted radio item referenced by a damaged screen-out condition."""

from copy import deepcopy
from hashlib import sha256
import json
import re


def _is_or(term):
    # Qualtrics has exported both spellings. Reject contradictory values.
    return {str(term[k]) for k in ("Conjuction", "Conjunction") if k in term} == {"Or"}


def _candidate(previous, branch):
    if (previous.type not in ("standard", "block") or branch.type != "branch"
            or len(branch.children) != 1 or branch.children[0].raw.get("Type") != "EndSurvey"):
        return
    logic = branch.raw.get("BranchLogic")
    if (not isinstance(logic, dict) or logic.keys() != {"0", "Type"}
            or logic["Type"] != "BooleanExpression" or not isinstance(logic["0"], dict)):
        return
    row = logic["0"]
    index = str(len(row) - 2)
    if row.get("Type") != "If" or len(row) < 3 or not isinstance(row.get(index), dict):
        return
    term = row[index]
    match = re.fullmatch(r"q://(QID[0-9]+)/SelectableChoice/([1-9][0-9]*)", str(term.get("LeftOperand")))
    if (not match or term.get("Type") != "Expression" or term.get("LogicType") != "Question"
            or term.get("QuestionID") != match[1] or term.get("QuestionIDFromLocator") != match[1]
            or not _is_or(term)
            or term.keys() - {"Type", "LogicType", "QuestionID", "QuestionIDFromLocator",
                              "Description", "Conjuction", "Conjunction", "LeftOperand"}
            or "Invalid Logic" not in str(term.get("Description"))):
        return
    return match[1], match[2], index


def _review(source, elements):
    if not source.flow:
        return {}
    steps = source.flow.children
    pairs = [(a, b, c) for a, b in zip(steps, steps[1:]) if (c := _candidate(a, b))]
    if len(pairs) != 1:
        return {}
    previous, branch, (qid, choice, index) = pairs[0]
    blocks = [b for b in source.blocks if b.id == previous.block_id]
    slots = [(b, s) for b in source.blocks for s in b.elements if s.question_id == qid]
    items = [e.get("Payload") for e in elements if e.get("Element") == "SQ" and e.get("PrimaryAttribute") == qid]
    if (len(blocks) != 1 or len(slots) != 1 or slots[0][0].type != "trash"
            or slots[0][1].raw != {"Type": "Question", "QuestionID": qid}
            or len(items) != 1 or not isinstance(items[0], dict)):
        return {}
    block, item = blocks[0], items[0]
    options = block.raw.get("Options") or {}
    if (not block.elements or block.type not in ("standard", "default")
            or not block.elements[-1].question_id or not isinstance(options, dict)
            or options.get("RandomizeQuestions", "false") not in ("false", False)
            or options.get("Looping") or item.get("QuestionID") != qid
            or item.get("QuestionType") != "MC" or item.get("Selector") not in ("SAVR", "SAHR")
            or not isinstance(item.get("Choices"), dict) or choice not in item["Choices"]
            or item.get("DisplayLogic") or item.get("SkipLogic") or item.get("QuestionJS")):
        return {}
    row = branch.raw["BranchLogic"]["0"]
    placed = {s.question_id for s in block.elements if s.question_id}
    for i in range(int(index)):
        test = row.get(str(i))
        if (not isinstance(test, dict) or test.get("LogicType") != "Question"
                or test.get("Operator") not in ("Selected", "NotSelected")
                or not isinstance(test.get("QuestionID"), str) or test["QuestionID"] not in placed
                or (i and not _is_or(test))):
            return {}

    def visit(step):
        yield step
        for child in step.children:
            yield from visit(child)

    nodes = list(visit(source.flow))
    exit_id = branch.children[0].id
    if (not branch.id or not block.id or not exit_id or sum(n.id == branch.id for n in nodes) != 1
            or sum(n.id == exit_id for n in nodes) != 1
            or sum(e.get("Element") == "BL" for e in elements) != 1
            or sum(e.get("Element") == "FL" for e in elements) != 1
            or sum(n.block_id == block.id for n in nodes) != 1
            or any(n.block_id == slots[0][0].id for n in nodes)):
        return {}
    return {branch.id: dict(
        block_id=block.id, after_qid=block.elements[-1].question_id, question_id=qid,
        choice_id=choice, term=index, exit_id=exit_id, operator=None,
    )}


def bind_restored_screens(data, source, decisions):
    """Append the reviewed question to the preceding page in a working copy."""
    elements = data["SurveyElements"]
    review = _review(source, elements)
    if not review and decisions is None:
        return data, {}
    digest = sha256(json.dumps(data, separators=(",", ":")).encode()).hexdigest()
    for record in review.values():
        record["source_hash"] = digest
    if decisions is None:
        return data, review
    if not review or not isinstance(decisions, dict) or decisions.keys() != review.keys():
        raise ValueError("Use the current restored_screens record for this survey")
    flow_id, = review
    entry = decisions[flow_id]
    if (not isinstance(entry, dict) or entry.get("operator") not in ("Selected", "NotSelected")
            or dict(entry, operator=None) != review[flow_id]):
        raise ValueError("Keep the restored_screens placement and confirm Selected or NotSelected")
    revised = deepcopy(data)
    elements = revised["SurveyElements"]
    blocks, = [e["Payload"] for e in elements if e.get("Element") == "BL"]
    if isinstance(blocks, dict):
        blocks = list(blocks.values())
    target, = [b for b in blocks if b.get("ID") == entry["block_id"]]
    slot = dict(Type="Question", QuestionID=entry["question_id"])
    trash, = [b for b in blocks if slot in (b.get("BlockElements") or [])]
    trash["BlockElements"].remove(slot)
    target["BlockElements"].append(slot)
    root, = [e["Payload"] for e in elements if e.get("Element") == "FL"]
    branch, = [s for s in root["Flow"] if s.get("FlowID") == flow_id]
    term = branch["BranchLogic"]["0"][entry["term"]]
    term.update(Operator=entry["operator"], ChoiceLocator=term["LeftOperand"])
    term.pop("Description")
    return revised, deepcopy(decisions)
