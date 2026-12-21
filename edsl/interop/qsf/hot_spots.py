"""Map named Qualtrics regions to native checkboxes or rating grids and Humanize polygons."""

import re

from ...coop.coop_humanize_schema import HotSpot
from ...questions import QuestionCheckBox, QuestionMatrix
from ...scenarios import FileStore
from .display_graphics import bind_graphic
from .logic import boolean_expression
from .prompt_content import styled_prompt
from .questions import display, labels, static_message_text, unreferenced_question


def trailing_region_labels(q, raw, source):
    """Find unused choice labels after a complete sequence of On/Off polygons."""
    regions = raw.get("Regions")
    if (
        not source or raw.get("Selector") != "OnOff"
        or not isinstance(regions, list) or not 2 <= len(regions) < len(q.choices)
        or raw.get("Validation") != {"Settings": {"Type": "None"}}
        or raw.get("DefaultChoices")
        or raw.keys() - {
            "QuestionText", "QuestionDescription", "QuestionID", "QuestionType", "Selector",
            "DataExportTag", "DataVisibility", "Configuration", "Choices", "ChoiceOrder",
            "DefaultChoices", "Validation", "GradingData", "Language", "NextChoiceId",
            "NextAnswerId", "Height", "Width", "GraphicID", "GraphicVersion", "Regions",
            "Visibility", "DisplayLogic", "Answers",
        }
    ):
        return {}
    ids = [c.id for c in q.choices]
    choices = raw["Choices"]
    if (
        len(set(ids)) != len(ids) or set(ids) != set(choices)
        or ids != [str(k) for k in raw["ChoiceOrder"]]
        or any(not isinstance(r, dict) for r in regions)
        or [str(r.get("ChoiceID")) for r in regions] != ids[:len(regions)]
        or any(
            not isinstance(c, dict) or set(c) != {"Display"}
            or not isinstance(c["Display"], str) or not c["Display"].strip()
            or any(t in c["Display"] for t in ("${", "{{", "{%", "{#"))
            for c in choices.values()
        )
    ):
        return {}
    if not unreferenced_question(source, q.id):
        return {}
    return {cid: choices[cid]["Display"] for cid in ids[len(regions):]}


def _coordinate(value, bound):
    # Resizing a region can export an edge as e.g. -5.3e-15 pixels.
    if type(value) not in (float, int) or type(bound) is not int or not -1e-9 <= value <= bound + 1e-9:
        raise ValueError("Hot Spot point outside its image")
    return min(bound, max(0, value))


def exact_region_count(raw):
    """Recognize a single equality on the On column of a Hot Spot."""
    if raw.get("QuestionType") != "HotSpot" or raw.get("Selector") != "OnOff":
        return None
    validation = raw.get("Validation")
    settings = validation.get("Settings") if isinstance(validation, dict) else None
    if not isinstance(settings, dict) or settings.get("Type") != "CustomValidation":
        return None
    custom = settings.get("CustomValidation")
    if not isinstance(custom, dict) or custom.keys() - {"Logic", "Message"}:
        return None
    message = custom.get("Message")
    if message is not None and (
        not isinstance(message, dict) or message.get("subMessageID") not in ("VE_ERROR", "VE_FORCE_RESPONSE")
        or message.keys() - {"subMessageID", "libraryID", "messageID", "description"}
        or not all(isinstance(v, str) for v in message.values())
    ):
        return None
    logic = custom.get("Logic")
    if not isinstance(logic, dict) or set(logic) != {"Type", "0"} or logic["Type"] != "BooleanExpression":
        return None
    group = logic["0"]
    if not isinstance(group, dict) or set(group) != {"Type", "0"} or group["Type"] != "If":
        return None
    test = group["0"]
    if not isinstance(test, dict):
        return None
    source = test.get("QuestionID")
    count = test.get("RightOperand")
    if (not isinstance(source, str) or not re.fullmatch(r"[A-Za-z0-9_]+", source)
            or not isinstance(count, str) or not re.fullmatch(r"[1-9][0-9]{0,5}", count)):
        return None
    locator = f"q://{source}/SelectedAnswerCount/2"
    if {k: v for k, v in test.items() if k != "Description"} != {
        "QuestionID": source, "QuestionIsInLoop": "no", "QuestionIDFromLocator": source,
        "LogicType": "Question", "Type": "Expression", "ChoiceLocator": locator,
        "LeftOperand": locator, "Operator": "EqualTo", "RightOperand": count,
    }:
        return None
    return dict(source_id=source, count=int(count), message=message)


def prior_region_count(compiler, source, target, count):
    """Prove the count at its owner. Do not impose it again on the later image."""
    from .randomization import uses_source_order

    if (compiler.scripted or source not in compiler.earlier_answers
            or any(compiler.question_placements[k] != 1 or k in compiler.duplicate_qids
                   for k in (source, target))):
        return False
    _, items = compiler.earlier_answers[source]
    if (len(items) != 1 or items[0].question_type != "checkbox"
            or items[0].question_name not in compiler.hot_spot_settings
            or items[0].min_selections != count or items[0].max_selections != count
            or compiler.hot_spot_settings[items[0].question_name]["optional"]):
        return False
    # Direct, fixed root blocks only. An intervening draw cannot change
    # the source answer. A conditional or skipped source is not proof.
    blocks = {b.id: b for b in compiler.source.blocks}
    seen = False
    for node in compiler.source.flow.children:
        if node.type not in ("block", "standard") or node.block_id not in blocks:
            continue
        block = blocks[node.block_id]
        ids = [e.question_id for e in block.elements]
        if source not in ids and target not in ids:
            continue
        if (not uses_source_order(block) or (block.raw.get("Options") or {}).get("Looping")
                or any(e.raw.get("SkipLogic") or compiler.raw.get(e.question_id, {}).get("SkipLogic")
                       for e in block.elements)):
            return False
        for qid in ids:
            if qid == source:
                seen = True
            if qid == target:
                return seen
    return False


def region_selected(test, source, question, item):
    """Resolve the On cell by source ID, independent of the polygon order."""
    from ...surveys.in_page_conditions import literal

    if (test.get("Type") != "Expression" or test.get("LogicType") != "Question"
            or test.get("QuestionIDFromLocator", source) != source
            or test.get("QuestionIsInLoop") not in (None, "no")
            or test.get("Operator") not in ("Selected", "NotSelected")
            or test.get("RightOperand") not in (None, "")
            or not test.get("ChoiceLocator") or test.get("ChoiceLocator") != test.get("LeftOperand")
            or item.question_type != "checkbox" or item.question_options != labels(question.choices)):
        return None
    for choice, label in zip(question.choices, item.question_options):
        if test["ChoiceLocator"] == f"q://{source}/SelectableChoice/{choice.id}/2":
            op = "in" if test["Operator"] == "Selected" else "not in"
            name = item.question_name
            return "'{{ " + f"{literal(label)} {op} ({name}.answer or [])" + " }}' == 'True'"
    return None


def _requires_region(custom, qid):
    """Recognize the native require-response rule encoded in the custom editor."""
    if not isinstance(custom, dict) or custom.keys() - {"Logic", "Message"}:
        return False
    message = custom.get("Message")
    if message is not None and (
        not isinstance(message, dict) or message.get("subMessageID") != "VE_FORCE_RESPONSE"
    ):
        return False
    locator = f"q://{qid}/SelectedAnswerCount/2"
    expected = {
        "QuestionID": qid, "QuestionIsInLoop": "no", "QuestionIDFromLocator": qid,
        "LogicType": "Question", "Type": "Expression", "ChoiceLocator": locator,
        "LeftOperand": locator, "Operator": "GreaterThanOrEqual", "RightOperand": "1",
    }

    def required(test):
        if {k: v for k, v in test.items() if k != "Description"} == expected:
            return "required"

    return boolean_expression(custom.get("Logic"), required) == "required"


def _preselected(defaults, by_id, high):
    if not defaults:
        return []
    if not isinstance(defaults, dict) or defaults.keys() - by_id.keys():
        raise ValueError("Unknown Hot Spot default region")
    selected = []
    for cid, label in by_id.items():
        # Unspecified regions start off. The source answer IDs are 1 (off) and 2 (on).
        if cid not in defaults:
            continue
        entry = defaults[cid]
        if not isinstance(entry, dict) or set(entry) != {"Value"} or str(entry["Value"]) not in ("1", "2"):
            raise ValueError("Unknown Hot Spot default state")
        if str(entry["Value"]) == "2":
            selected.append(label)
    if len(selected) > high:
        raise ValueError("Too many Hot Spot defaults")
    return selected


def _limits(validation, count, qid, ratings, exact=None):
    if not isinstance(validation, dict) or not isinstance(validation.get("Settings", {}), dict):
        raise ValueError("Invalid Hot Spot validation")
    settings = validation.get("Settings") or {}
    if validation.keys() - {"Settings"} or settings.keys() - {
        "Type", "MinChoices", "MaxChoices", "ForceResponse", "ForceResponseType", "CustomValidation",
    }:
        raise ValueError("Unsupported Hot Spot validation")
    mode = settings.get("Type")
    required = not ratings and mode == "CustomValidation" and _requires_region(settings.get("CustomValidation"), qid)
    if required or exact:
        mode = "None"
    if (
        mode not in (None, "None", "MinChoices", "MaxChoices", "ChoiceRange")
        or settings.get("ForceResponse") not in (None, "ON", "OFF")
        or settings.get("ForceResponseType") not in (None, "ON", "OFF")
    ):
        raise ValueError("Custom Hot Spot validation requires review")
    # Inactive validation editors can leave old ranges and custom logic behind.
    low = 0
    if mode in ("MinChoices", "ChoiceRange"):
        if not (mode == "ChoiceRange" and settings["MinChoices"] == ""):
            low = int(str(settings["MinChoices"]))
    high = int(str(settings["MaxChoices"])) if mode in ("MaxChoices", "ChoiceRange") else count
    if exact and exact["source_id"] == qid:
        low = high = exact["count"]
    if required or settings.get("ForceResponse") == "ON":
        low = max(low, 1)
    if not 0 <= low <= high <= count or high == 0:
        raise ValueError("Invalid Hot Spot selection limits")
    return low, high


def hot_spot(q, raw, name, graphics, fields, used, css, *, exact=None):
    ratings = raw.get("Selector") == "LikeDislike"
    states = ["Dislike", "Neutral", "Like"] if ratings else ["Off", "On"]
    if (
        raw.get("Selector") not in ("OnOff", "LikeDislike")
        or (ratings and raw.get("DefaultChoices"))
        or raw.get("Visibility") not in ("AlwaysVisible", "HiddenUntilHover")
        or raw.get("Answers") != {str(i): {"Display": s} for i, s in enumerate(states, 1)}
        or any(raw.get(key) for key in (
            "Language", "QuestionJS", "Randomization", "DynamicChoices",
            "GradingData", "ChoiceDisplayLogic",
        ))
        or not isinstance(raw.get("DataVisibility") or {}, dict)
        or any((raw.get("DataVisibility") or {}).values())
        or not isinstance(raw.get("Configuration") or {}, dict)
        or (raw.get("Configuration") or {}).keys() - {"QuestionDescriptionOption"}
    ):
        raise ValueError("Unsupported Hot Spot interaction or settings")
    graphic = raw.get("GraphicID")
    if not re.fullmatch(r"IM_[A-Za-z0-9]+", graphic or ""):
        raise ValueError("Hot Spot requires a source library graphic")
    key = graphic, str(raw.get("GraphicVersion", ""))
    image = graphics.get(key, graphics.get(graphic))
    if not isinstance(image, FileStore) or image.mime_type not in (
        "image/png", "image/jpeg", "image/gif", "image/webp",
    ) or not image.base64_string:
        raise ValueError("Supply the Hot Spot raster in graphics")
    options = labels(q.choices)
    by_id = {choice.id: label for choice, label in zip(q.choices, options)}
    if (
        not options or set(by_id) != set(raw["Choices"])
        or list(by_id) != [str(i) for i in raw["ChoiceOrder"]]
        or any(token in text for text in [q.raw_text, *options] for token in ("${", "{{", "{%", "{#"))
    ):
        raise ValueError("Unresolved Hot Spot choices or caption")
    polygons = {}
    for region in raw["Regions"]:
        cid = str(region["ChoiceID"])
        if (
            region["Type"] != "Polygon" or not isinstance(region["Shapes"], list) or len(region["Shapes"]) != 1
            or region["Description"] != raw["Choices"][cid]["Display"]
            or by_id[cid] in polygons
        ):
            raise ValueError("Hot Spot needs one polygon per choice")
        polygons[by_id[cid]] = [
            [_coordinate(p["X"], raw["Width"]), _coordinate(p["Y"], raw["Height"])]
            for p in region["Shapes"][0]
        ]
    low, high = _limits(raw.get("Validation") or {}, len(options), q.id, ratings, exact)
    selected = _preselected(raw.get("DefaultChoices"), by_id, high)
    rules = {}
    caption = static_message_text(raw, display(q.raw_text), name, rules)
    content = None
    if caption is None:
        content, rules[name] = styled_prompt(q.raw_text, name, graphic=True)
        caption = display(q.raw_text)
    shape = HotSpot(
        width=raw["Width"], height=raw["Height"], regions=polygons,
        show_outlines=raw["Visibility"] == "AlwaysVisible", prompt_content=content,
    )
    shape.validate_options(options)
    field = bind_graphic(key, image, fields, used)
    prompt = (caption + "\n\n" if caption else "") + "![]({{ scenario." + field + " }})"
    if ratings:
        item = QuestionMatrix(
            question_name=name, question_text=prompt, question_items=options,
            question_options=states, neutral_option="Neutral", min_non_neutral=low, max_non_neutral=high,
        )
        # Models see the raster without Coopr's interactive SVG overlay.
        item.question_presentation = (
            str(item.question_presentation)
            + f"\nImage regions in pixels from the top left ({shape.width} by {shape.height}):"
            + "".join(f"\nRow {i}: {polygons[row]}" for i, row in enumerate(options))
        )
        css.update(rules)
        return item, {
            "hot_spot": shape.model_dump(mode="json", exclude_none=True),
            "optional": low == 0,
        }
    item = QuestionCheckBox(
        question_name=name, question_text=prompt, question_options=options,
        min_selections=low, max_selections=high,
    )
    if selected:
        item.question_presentation = (
            str(item.question_presentation)
            + "\nInitially selected regions: " + ", ".join(selected) + "."
        )
    css.update(rules)
    return item, {
        **({"preselected_options": selected} if selected else {}),
        "hot_spot": shape.model_dump(mode="json", exclude_none=True),
        "optional": low == 0, "select_all": None,
    }
