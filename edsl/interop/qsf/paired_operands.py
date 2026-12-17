"""Recognize a local answer operand copied between mutually exclusive flow branches."""

from collections import Counter
import re

from .logic import inactive_question_test


def _term(node):
    logic = node.branch_logic
    if (node.type != "branch" or not node.children or not isinstance(logic, dict)
            or node.raw.keys() - {"Type", "FlowID", "Description", "BranchLogic", "Flow"}):
        return
    group = logic.get("0")
    if (set(logic) == {"Type", "0"} and logic["Type"] == "BooleanExpression"
            and isinstance(group, dict) and set(group) == {"Type", "0"}
            and group["Type"] == "If" and isinstance(group["0"], dict)
            and group["0"].get("Operator") == "Selected"):
        return group["0"]


def _choice(compiler, key):
    raw = compiler.raw.get(key, {})
    ids = raw.get("ChoiceOrder")
    choices = raw.get("Choices")
    visibility = raw.get("DataVisibility") or {}
    if (compiler.question_placements[key] != 1 or key in compiler.duplicate_qids
            or raw.get("QuestionType") != "MC" or raw.get("Selector") not in ("SAVR", "SAHR")
            or raw.get("QuestionID") != key or raw.get("SubSelector") != "TX"
            or not isinstance(ids, list) or len(ids) != 2 or not isinstance(choices, dict)
            or sorted(map(str, ids)) != sorted(choices)
            or any(not isinstance(c, dict) or set(c) != {"Display"} or not isinstance(c["Display"], str)
                   or not c["Display"].strip() or "$" in c["Display"] for c in choices.values())
            or len({c["Display"] for c in choices.values()}) != len(ids)
            or not isinstance(visibility, dict) or visibility.get("Hidden") or raw.get("DefaultChoices")
            or raw.keys() - {
                "QuestionText", "QuestionText_Unsafe", "QuestionDescription", "DataExportTag", "DataVisibility",
                "QuestionType", "QuestionID", "Selector", "SubSelector", "Configuration", "Choices",
                "ChoiceOrder", "Validation", "Language", "NextChoiceId", "NextAnswerId",
                "DefaultChoices", "GradingData",
            }):
        return
    return list(map(str, ids))


def _nodes(root, path=()):
    yield path, root
    for i, child in enumerate(root.children):
        yield from _nodes(child, (*path, i))


def _shape(node):
    return (node.type, node.randomizer, tuple(map(_shape, node.children)))


def _placement(compiler, tree, key):
    for path, node in tree.items():
        if node.type in ("block", "standard"):
            block = compiler.blocks.get(node.block_id)
            if block and len(block.elements) == 1 and block.elements[0].question_id == key:
                return path


def paired_operand(compiler, branch_id, test):
    """Require the literal operand, both source placements and a parallel test to agree."""
    if test.get("Operator") != "Selected":
        return
    other = test.get("QuestionID")
    locator = test.get("ChoiceLocator")
    if (not isinstance(locator, str) or not isinstance(other, str)
            or not re.fullmatch(r"QID[0-9]+", other)
            or test.get("QuestionIDFromLocator") != other or locator.startswith(f"q://{other}/")):
        return
    match = re.fullmatch(r"q://(QID[0-9]+)/SelectableChoice/([0-9]+)", locator)
    if not match:
        return
    key, cid = match.groups()
    local = dict(test, QuestionID=key, QuestionIDFromLocator=key)
    if (not inactive_question_test(local) or compiler.referenced[key] != 1
            or compiler.referenced[other]):
        return
    ids = _choice(compiler, key)
    if not ids or cid not in ids or ids != _choice(compiler, other):
        return
    tags = [compiler.raw[k].get("DataExportTag") for k in (key, other)]
    if not all(isinstance(t, str) and re.fullmatch(r".+_[a-zA-Z0-9]+", t) for t in tags):
        return
    if tags[0] == tags[1] or tags[0].rsplit("_", 1)[0] != tags[1].rsplit("_", 1)[0]:
        return

    root = compiler.source.flow
    counts = Counter(node.id for _, node in _nodes(root))
    if not branch_id or counts[branch_id] != 1:
        return
    path, = [p for p, n in _nodes(root) if n.id == branch_id]
    if len(path) < 2:
        return
    arm = root.children[path[0]]
    guard = _term(arm)
    if not guard or not arm.id or counts[arm.id] != 1 or not (gate := inactive_question_test(guard)):
        return
    options = _choice(compiler, gate)
    if not options or gate not in compiler.earlier_answers:
        return
    first = guard["ChoiceLocator"].split("/")[-1]
    here = dict(_nodes(arm))
    at = _placement(compiler, here, key)
    # The answer must precede the test, either in an earlier step of the
    # route or earlier in the same group. Never infer cross-arm visibility.
    if not at or at >= path[1:] or _term(here[path[1:]]) != test:
        return
    for depth, (a, b) in enumerate(zip(at, path[1:])):
        if a != b:
            if here[at[:depth]].type not in ("branch", "group"):
                return
            break
    for peer in root.children[path[0] + 1:]:
        choice = _term(peer)
        if (not choice or not peer.id or counts[peer.id] != 1 or inactive_question_test(choice) != gate
                or {first, choice["ChoiceLocator"].split("/")[-1]} != set(options)
                or len(peer.children) != len(arm.children)):
            continue
        there = dict(_nodes(peer))
        witness = there.get(path[1:])
        if (not witness or not witness.id or counts[witness.id] != 1
                or _placement(compiler, there, other) != at
                or any(_shape(arm.children[i]) != _shape(peer.children[i]) for i in {at[0], path[1]})):
            continue
        control = _term(witness)
        if (not control or inactive_question_test(control) != other
                or control["ChoiceLocator"] != f"q://{other}/SelectableChoice/{cid}"):
            continue
        return local, dict(kind="paired_branch_operand", flow_id=branch_id, qid=key,
                           copied_qid=other, choice_id=cid, witness_flow_id=witness.id,
                           branch_ids=[arm.id, peer.id], gate_qid=gate)
