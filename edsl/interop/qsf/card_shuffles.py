"""Review a missing picture deck order in a balanced choice experiment."""

from collections import Counter

from .choices import simple_order


def _deck(q):
    """Match one image-only pool with a single destination and an exact pick count."""
    if (q.get("QuestionType") != "PGR" or q.get("Selector") != "DragAndDrop"
            or q.get("SubSelector") != "Columns" or q.get("NumberOfGroups") != 1
            or any(q.get(k) for k in (
                "DefaultChoices", "DynamicChoices", "ChoiceDisplayLogic", "SkipLogic", "DisplayLogic",
                "InPageDisplayLogic", "Language", "GradingData", "AnswerRandomization", "QuestionJS",
            ))):
        return
    config = q.get("Configuration", {})
    if (not isinstance(config, dict)
            or config.keys() - {"QuestionDescriptionOption", "Stack", "StackItemsInGroups"}
            or any(config.get(k, False) is not False for k in ("Stack", "StackItemsInGroups"))):
        return
    groups = q.get("Groups")
    if (not isinstance(groups, list) or len(groups) != 1 or not isinstance(groups[0], str)
            or not groups[0].strip()):
        return
    choices = q.get("Choices")
    order = q.get("ChoiceOrder")
    if (not isinstance(choices, dict) or not isinstance(order, list)
            or sorted(map(str, order)) != sorted(choices)):
        return
    for item in choices.values():
        if (not isinstance(item, dict) or item.keys() - {"Image", "Display"}
                or item.get("Display") or not isinstance(item.get("Image"), dict)
                or not item["Image"].get("ImageLocation")):
            return
    validation = q.get("Validation")
    if not isinstance(validation, dict) or set(validation) != {"Settings"}:
        return
    rule = validation["Settings"]
    if (not isinstance(rule, dict) or rule.keys() - {"Type", "ForceResponse", "MinChoices", "MaxChoices"}
            or rule.get("Type") not in ("GroupChoiceRange", "ChoiceRange")
            or rule.get("ForceResponse") not in ("ON", "OFF")
            or rule.get("MinChoices") != rule.get("MaxChoices")
            or len(str(rule.get("MinChoices"))) > len(str(len(order)))
            or not str(rule.get("MinChoices")).isdecimal()
            or not 0 < int(rule["MinChoices"]) < len(order)):
        return
    return groups[0], rule["ForceResponse"]


def infer_card_shuffles(source, data, placements, layouts):
    """Require a single missing order and unanimous shuffles in parallel arms."""
    if len(layouts) != 1:
        return {}
    target, = layouts
    questions = {}
    for element in data["SurveyElements"]:
        if element.get("Element") != "SQ":
            continue
        qid = element.get("PrimaryAttribute")
        raw = element.get("Payload")
        if (not isinstance(qid, str) or qid in questions or not isinstance(raw, dict)
                or raw.get("QuestionID") != qid or raw.get("QuestionJS")):
            return {}
        questions[qid] = raw
    profile = _deck(questions.get(target, {}))
    if not profile:
        return {}
    policy = questions[target]["Randomization"]
    if policy.keys() - {"Type", "TotalRandSubset", "Advanced"}:
        return {}
    blocks = {b.id: b for b in source.blocks}
    if len(blocks) != len(source.blocks):
        return {}
    visits = Counter(e.question_id for b in source.blocks for e in b.elements if e.kind == "question")
    for draw in source.flow.children:
        if (not draw.id or draw.type != "randomizer" or draw.raw.get("SubSet") != 1
                or draw.raw.get("EvenPresentation") is not True or len(draw.children) < 3):
            continue
        ids = []
        for arm in draw.children:
            block = blocks.get(arm.block_id)
            if (arm.type not in ("block", "standard") or arm.children or not block
                    or placements.get(block.id) != 1 or len(block.elements) != 1):
                break
            options = block.raw.get("Options") or {}
            if (not isinstance(options, dict) or options.keys() - {
                "BlockLocking", "RandomizeQuestions", "BlockVisibility"
            } or options.get("BlockVisibility") not in (None, "Expanded", "Collapsed")
                    or options.get("RandomizeQuestions") not in (None, False, "false")):
                break
            item, = block.elements
            key = item.question_id
            if (item.kind != "question" or item.raw.get("SkipLogic") or visits[key] != 1
                    or key not in questions or _deck(questions[key]) != profile
                    or (key != target and not simple_order(questions[key].get("Randomization"), "All"))):
                break
            ids.append(key)
        if len(ids) == len(draw.children) and target in ids and len(set(ids)) == len(ids):
            return {target: dict(flow_id=draw.id, witnesses=[k for k in ids if k != target],
                                 choice_ids=layouts[target]["choice_ids"].copy(), randomization={"Type": "All"})}
    return {}
