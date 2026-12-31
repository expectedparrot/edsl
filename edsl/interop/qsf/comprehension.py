"""Preserve a required radio choice independently of where it appears on screen."""

from .peer_orders import _plain_axis


def required_radio(raw):
    """A single active, local Selected expression on a static, required radio list."""
    if (raw.get("QuestionType") != "MC" or raw.get("Selector") not in ("SAHR", "SAVR")
            or raw.get("SubSelector") != "TX" or not isinstance(raw.get("QuestionID"), str)
            or any(raw.get(k) for k in (
                "DynamicChoices", "DynamicChoicesData", "ChoiceDisplayLogic", "ChoiceGroups",
                "ChoiceRandomization", "DefaultChoices", "QuestionJS", "Language",
            ))):
        return
    validation = raw.get("Validation")
    if not isinstance(validation, dict) or set(validation) != {"Settings"}:
        return
    settings = validation["Settings"]
    if (not isinstance(settings, dict) or settings.get("Type") != "CustomValidation"
            or settings.get("ForceResponse") != "ON" or settings.get("ForceResponseType", "ON") != "ON"
            or settings.keys() - {"Type", "CustomValidation", "ForceResponse", "ForceResponseType"}):
        return
    custom = settings.get("CustomValidation")
    if not isinstance(custom, dict) or custom.keys() - {"Logic", "Message"}:
        return
    logic = custom.get("Logic")
    for kind in ("BooleanExpression", "If"):
        if not isinstance(logic, dict) or set(logic) != {"Type", "0"} or logic["Type"] != kind:
            return
        logic = logic["0"]
    key = raw["QuestionID"]
    if (not isinstance(logic, dict) or logic.get("Type") != "Expression"
            or logic.get("LogicType") != "Question" or logic.get("Operator") != "Selected"
            or logic.get("QuestionID") != key or logic.get("QuestionIDFromLocator", key) != key
            or logic.get("QuestionIsInLoop") not in (None, "no")
            or logic.keys() - {"Type", "LogicType", "Operator", "QuestionID", "QuestionIDFromLocator",
                              "QuestionIsInLoop", "ChoiceLocator", "LeftOperand", "Description"}):
        return
    axis = _plain_axis(raw, "Choices", "ChoiceOrder")
    if not axis:
        return
    for cid, label in axis:
        locator = f"q://{key}/SelectableChoice/{cid}"
        if (cid.isdecimal() and logic.get("ChoiceLocator") == locator and logic.get("LeftOperand") == locator):
            return dict(choice_id=cid, answer=label)


def radio_setting(raw, item):
    """Only require a choice present on every render, including a shuffled visit."""
    if (item.question_type != "multiple_choice" or getattr(item, "option_sample_size", None) is not None
            or getattr(item, "option_labels", None) or getattr(item, "option_content", None)):
        return
    required = required_radio(raw)
    if required and item.question_options == [v for _, v in _plain_axis(raw, "Choices", "ChoiceOrder")]:
        return required


def _check(raw, kind):
    """Compare IDs, labels and the validated ID, never the grade or position alone."""
    from .peer_orders import _plain

    match = required_radio(raw)
    if (not match or not _plain(raw) or raw.get("GradingData")
            or raw.get("Randomization") != {"Type": kind, "Advanced": None, "TotalRandSubset": ""}):
        return
    axis = _plain_axis(raw, "Choices", "ChoiceOrder")
    ids = [cid for cid, _ in axis]
    if len(ids) < 3 or raw.get("RecodeValues") not in (None, dict(zip(ids, ids))):
        return
    normalized = tuple((k, label.rstrip(".")) for k, label in axis)
    if all(label for _, label in normalized) and len({label for _, label in normalized}) == len(axis):
        return normalized, match["choice_id"]


def _balanced(node):
    return (node.type == "randomizer" and node.id and not node.raw.get("BranchLogic")
            and node.randomizer and node.randomizer.present == 1 and node.randomizer.evenly)


def _arms(draw):
    """Two instruction paths, or single scenarios plus a draw of combined scenarios."""
    if not _balanced(draw):
        return
    if all(a.type == "branch" and a.children for a in draw.children):
        yield "separate_pages", [a.children[0] for a in draw.children], []
    nested = [a for a in draw.children if _balanced(a)]
    singles = [a for a in draw.children if a.type in ("standard", "block")]
    if len(nested) == 1 and len(singles) == 2 and len(draw.children) == 3:
        yield "joint_page", nested[0].children, singles


def _leading_checks(node, blocks, placements, bank, counts, mode):
    from .peer_orders import _plain

    if (node.type not in ("standard", "block") or node.children or not node.id
            or placements.get(node.block_id) != 1 or node.block_id not in blocks):
        return
    block = blocks[node.block_id]
    options = block.get("Options") or {}
    if (block.get("Type") == "Trash" or not isinstance(options, dict)
            or options.get("RandomizeQuestions") not in (None, "false", False)
            or options.get("Randomization") or options.get("Looping") not in (None, "None")):
        return
    pages = [[]]
    for e in block.get("BlockElements") or []:
        if e == {"Type": "Page Break"}:
            pages.append([])
            if len(pages) > (3 if mode == "separate_pages" else 1):
                break
            continue
        if not isinstance(e, dict) or e.get("Type") != "Question" or e.get("SkipLogic"):
            return
        key = e.get("QuestionID")
        if key not in bank or counts[key] != 1 or not _plain(bank[key]):
            return
        pages[-1].append(key)
    if not pages[0] or bank[pages[0][0]].get("QuestionType") != "DB":
        return
    if mode == "separate_pages":
        if (len(pages) < 3 or len(pages[0]) not in (1, 2)
                or (len(pages[0]) == 2 and bank[pages[0][1]].get("QuestionType") != "Timing")
                or len(pages[1]) != 1 or len(pages[2]) != 1):
            return
        return pages[1] + pages[2]
    if len(pages[0]) == (2 if mode == "single" else 3):
        return pages[0][1:]


def infer_check_orders(source, data, placements, layouts):
    """Draft paired comprehension checks without using either missing layout as a witness."""
    from collections import Counter
    from .questions import display

    if len(layouts) < 2 or source.flow.type != "root" or source.flow.raw.get("BranchLogic"):
        return {}
    bank = {}
    for element in data["SurveyElements"]:
        if element["Element"] == "SQ":
            key, raw = element.get("PrimaryAttribute"), element["Payload"]
            if not isinstance(key, str) or key in bank or raw.get("QuestionID") != key:
                return {}
            bank[key] = raw
    if not layouts.keys() <= bank.keys():
        return {}
    first_key = next(iter(layouts))
    first = bank[first_key]
    ids = layouts[first_key]["choice_ids"]
    reference = _check(first, "Advanced")
    if not reference:
        return {}
    blocks = {block.id: block.raw for block in source.blocks}
    if len(blocks) != len(source.blocks):
        return {}
    counts = Counter(e.get("QuestionID") for b in blocks.values() for e in b.get("BlockElements") or []
                     if isinstance(e, dict) and e.get("Type") == "Question")
    for draw in source.flow.children:
        for mode, arms, singles in _arms(draw):
            if len(arms) != len(layouts):
                continue
            pairs = [_leading_checks(a, blocks, placements, bank, counts, mode) for a in arms]
            if not all(pairs) or {p[0] for p in pairs} != layouts.keys():
                continue
            controls = [_leading_checks(a, blocks, placements, bank, counts, "single") for a in singles]
            if not all(controls):
                return {}
            peers = [pair[1] for pair in pairs]
            standalone = [c[0] for c in controls]
            for key in [*layouts, *peers, *standalone]:
                q = bank[key]
                check = _check(q, "Advanced" if key in layouts else "All")
                if (not check or check[1] != reference[1] or list(map(str, q["ChoiceOrder"])) != ids
                        or any(q.get(k) != first.get(k) for k in ("Selector", "Configuration", "RecodeValues"))):
                    return {}
                if key in layouts and (check != reference or not isinstance(q.get("QuestionText"), str)
                                       or not isinstance(first.get("QuestionText"), str)
                                       or not display(q["QuestionText"])
                                       or display(q["QuestionText"]) != display(first["QuestionText"])):
                    return {}
                if key in peers and check == reference:
                    return {}
            # The combined scenario explicitly shuffles the second check in
            # every variant, but its first check never has a saved pool.
            # Both lists also occur independently with an explicit shuffle.
            if mode == "joint_page":
                second = _check(bank[peers[0]], "All")
                if (any(_check(bank[k], "All") != second for k in peers)
                        or {_check(bank[k], "All") for k in standalone} != {reference, second}):
                    return {}
            return {
                key: dict(kind=mode, flow_id=draw.id, block_id=arm.block_id, witnesses=peers.copy(),
                          standalone=standalone.copy(), choice_ids=layouts[key]["choice_ids"].copy(),
                          randomization={"Type": "None" if mode == "joint_page" else "All"})
                for arm, (key, _) in zip(arms, pairs, strict=True)
            }
    return {}
