"""Reopen an unused timed block with the inactive choices its page reads."""

from dataclasses import replace

from ...surveys.qsf_parser import FlowNode
from .logic import boolean_expression
from .randomization import uses_source_order
from .treatment import writer_counts


def _field_draw(root, controllers):
    """A set of mutually exclusive alternatives must use the original pick-one."""
    if len(controllers) == 1 and not controllers[0].get("DisplayLogic"):
        return []
    values = set()
    field = None
    for raw in controllers:
        logic = raw.get("DisplayLogic")
        if not isinstance(logic, dict) or not isinstance(logic.get("0"), dict):
            return None
        test = logic["0"].get("0")
        if (
            not isinstance(test, dict) or test.get("LogicType") != "EmbeddedField"
            or test.get("Operator") != "EqualTo" or test.get("Type") != "Expression"
            or not isinstance(test.get("LeftOperand"), str) or not test["LeftOperand"]
            or not isinstance(test.get("RightOperand"), str) or not test["RightOperand"]
            or (field is not None and test["LeftOperand"] != field)
            or boolean_expression(logic, lambda term: "match" if term is test else None) != "match"
        ):
            return None
        field = test["LeftOperand"]
        values.add(test["RightOperand"])
    if len(values) < 2 or len(values) != len(controllers):
        return None
    counts = writer_counts(root)
    if sum(n for k, n in counts.items() if k.casefold() == field.casefold()) != len(values):
        return None
    for draw in root.children:
        if (
            draw.type == "randomizer" and draw.id and draw.randomizer
            and draw.randomizer.present == 1 and draw.randomizer.evenly is not None
            and len(draw.children) == len(values)
            and all(
                arm.type == "embedded_data" and not arm.children and len(arm.embedded_fields) == 1
                and arm.embedded_fields[0].name == field
                and isinstance(arm.embedded_fields[0].value, str)
                for arm in draw.children
            )
            and {arm.embedded_fields[0].value for arm in draw.children} == values
        ):
            return [draw]
    return None


def timer_context(compiler, standalone, locations, active):
    """Extract one required choice or one choice per arm, never an entire trash block."""
    block, = standalone.blocks
    settings = block.raw.get("Options") or {}
    if not uses_source_order(block) or settings.get("Looping") or settings.get("LoopingOptions"):
        return None
    local = {q.id for q in standalone.questions}
    needed = set()

    def reference(test):
        qid = test.get("QuestionID")
        if not isinstance(qid, str):
            return None
        if qid in local:
            return "local"
        parent = compiler.raw.get(qid, {})
        locator = test.get("ChoiceLocator")
        choices = parent.get("Choices")
        if (
            test.get("LogicType") != "Question" or test.get("Type") != "Expression"
            or test.get("Operator") not in ("Selected", "NotSelected")
            or not isinstance(locator, str) or not isinstance(choices, dict)
            or locator.rsplit("/", 1)[-1] not in choices
            or locator != f"q://{qid}/SelectableChoice/{locator.rsplit('/', 1)[-1]}"
            or test.get("LeftOperand", locator) != locator
            or test.get("QuestionIDFromLocator", qid) != qid
        ):
            return None
        needed.add(qid)
        return "source"

    for qid in local:
        logic = compiler.raw[qid].get("DisplayLogic")
        if logic and not boolean_expression(logic, reference):
            return None
    if not needed or needed & (active | compiler.duplicate_qids):
        return None
    parents = set()
    for qid in needed:
        entries = locations.get(qid, [])
        question = compiler.questions.get(qid)
        raw = compiler.raw[qid]
        if (
            len(entries) != 1 or entries[0]["scope"] not in ("trash", "unused block")
            or not question or question.type != "single_choice" or raw.get("QuestionType") != "MC"
            or not question.validation or not question.validation.force_response
            or question.validation.type not in (None, "None")
            or any(raw.get(k) for k in (
                "QuestionJS", "SkipLogic", "DefaultChoices", "InPageDisplayLogic",
                "DynamicChoices", "ChoiceDisplayLogic", "Language", "ChoiceGroups",
            ))
            or any(not isinstance(c, dict) or c.get("TextEntry") or c.get("DisplayLogic")
                   for c in raw["Choices"].values())
        ):
            return None
        parents.add(entries[0]["block_id"])
    if len(parents) != 1:
        return None
    matches = [b for b in compiler.source.blocks if b.id in parents]
    if len(matches) != 1 or matches[0].id == block.id:
        return None
    parent, = matches
    options = parent.raw.get("Options") or {}
    if not uses_source_order(parent) or options.get("Looping") or options.get("LoopingOptions"):
        return None
    elements = [e for e in parent.elements if e.kind == "question" and e.question_id in needed]
    if len(elements) != len(needed) or any(e.raw.keys() - {"Type", "QuestionID"} for e in elements):
        return None
    ids = [e.question_id for e in elements]
    draws = _field_draw(compiler.source.flow, [compiler.raw[qid] for qid in ids])
    if draws is None:
        return None
    prior = replace(
        parent, name="Prior answers", type="standard", elements=elements,
        raw={"ID": parent.id, "Type": "Standard", "BlockElements": [e.raw for e in elements]},
    )
    source = replace(
        standalone, blocks=[prior, block],
        questions=[*(compiler.questions[k] for k in ids), *standalone.questions],
        flow=replace(standalone.flow, children=[
            *draws, FlowNode(id=None, type="block", block_id=parent.id), *standalone.flow.children,
        ]),
    )
    receipt = {"block_id": parent.id, "question_ids": ids}
    if draws:
        receipt.update(draw_flow_id=draws[0].id)
    return source, receipt
