"""Translate a Qualtrics Heat Map with a supplied raster stimulus."""

import re

from ...questions import QuestionImageClick
from .prompt_content import styled_prompt
from .questions import display, static_message_text


def region_index(test, qid, count):
    """Accept only a local, unambiguous ClickedIn locator."""
    if not isinstance(test, dict) or test.keys() - {
        "ChoiceLocator",
        "QuestionID",
        "QuestionIDFromLocator",
        "LeftOperand",
        "Type",
        "LogicType",
        "Operator",
        "Description",
        "Conjunction",
        "Conjuction",
        "QuestionIsInLoop",
        "RightOperand",
    }:
        return None
    locator = test.get("ChoiceLocator")
    if (
        test.get("Type") != "Expression"
        or test.get("LogicType") != "Question"
        or test.get("Operator") != "ClickedIn"
        or test.get("QuestionID") != qid
        or test.get("QuestionIDFromLocator", qid) != qid
        or test.get("LeftOperand", locator) != locator
        or test.get("QuestionIsInLoop", "no") != "no"
        or test.get("RightOperand") not in (None, "")
        or not isinstance(locator, str)
    ):
        return None
    match = re.fullmatch(r"q://" + re.escape(qid) + r"/Region/(0|[1-9][0-9]*)", locator)
    if match and len(match[1]) <= len(str(count)) and int(match[1]) < count:
        return int(match[1])
    return None


def _region_groups(validation, qid, count):
    if validation.get("Type") in (None, "None"):
        return []
    custom = validation.get("CustomValidation")
    error = "Custom Heat Map validation requires review"
    if (
        validation.get("Type") != "CustomValidation"
        or not isinstance(custom, dict)
        or custom.keys() - {"Logic", "Message"}
    ):
        raise ValueError(error)
    logic = custom.get("Logic")
    if (
        not isinstance(logic, dict)
        or set(logic) != {"Type", "0"}
        or logic["Type"] != "BooleanExpression"
    ):
        raise ValueError(error)
    clause = logic["0"]
    if (
        not isinstance(clause, dict)
        or clause.get("Type") != "If"
        or len(clause) < 2
        or set(clause) - {"Type"} != {str(i) for i in range(len(clause) - 1)}
    ):
        raise ValueError(error)
    indices = []
    join = None
    for i in range(len(clause) - 1):
        term = clause[str(i)]
        index = region_index(term, qid, count)
        if index is None:
            raise ValueError(error)
        # Qualtrics exports both spellings.
        op = term.get("Conjunction", term.get("Conjuction"))
        if (
            term.get("Conjuction", op) != op
            or (i == 0 and op is not None)
            or (i and op not in ("And", "Or"))
            or (join and join != op)
        ):
            raise ValueError(error)
        join = op
        indices.append(index)
    return [[i] for i in indices] if join == "And" else [indices]


def heat_map(q, raw, name, graphics, css, prompts):
    if raw.get("Selector") != "Image" or raw.get("QuestionJS"):
        raise ValueError("Custom Heat Map interaction requires review")
    config = raw.get("Configuration") or {}
    if (
        not isinstance(config, dict)
        or set(config) - {"QuestionDescriptionOption", "TextPosition"}
        or str(config.get("TextPosition", "above")).lower() not in {"above", "top"}
    ):
        raise ValueError("Heat Map layout requires review")
    validation = raw.get("Validation") or {}
    if not isinstance(validation, dict) or set(validation) - {"Settings"}:
        raise ValueError("Unrecognized Heat Map validation")
    validation = validation.get("Settings", {})
    if not isinstance(validation, dict) or set(validation) - {
        "Type",
        "ForceResponse",
        "ForceResponseType",
        "CustomValidation",
    }:
        raise ValueError("Unrecognized Heat Map validation settings")
    if not isinstance(raw.get("Regions", []), list):
        raise ValueError("Unsupported Heat Map regions")
    groups = _region_groups(validation, q.id, len(raw.get("Regions", [])))
    if validation.get("ForceResponseType") not in (None, "ON", "OFF"):
        raise ValueError("Custom Heat Map validation requires review")
    graphic_id = raw.get("GraphicID")
    image = graphics.get(
        (graphic_id, str(raw.get("GraphicVersion", ""))), graphics.get(graphic_id)
    )
    if not graphic_id or image is None:
        raise ValueError(f"Provide the raster for GraphicID {graphic_id!r} in graphics")
    clicks = raw["Clicks"]
    if (
        type(clicks) is not int
        or clicks < 1
        or len(raw["Choices"]) != clicks
        or not isinstance(raw["Choices"], dict)
        or any(c != {"Display": "X,Y"} for c in raw["Choices"].values())
        or set(raw["Choices"]) != {str(i) for i in range(1, clicks + 1)}
    ):
        raise ValueError("Heat Map click slots disagree with the source choices")
    forced = validation.get("ForceResponse", "OFF")
    if forced not in ("ON", "OFF"):
        raise ValueError("Heat Map required click count needs review")
    regions = []
    for region in raw.get("Regions", []):
        if not isinstance(region, dict) or region.get("Type") != "Polygon":
            raise ValueError("Unsupported Heat Map region geometry")
        polygons = [
            [{"x": p["X"], "y": p["Y"]} for p in shape] for shape in region["Shapes"]
        ]
        regions.append({"name": region["Description"], "polygons": polygons})
    prompt = static_message_text(raw, display(q.raw_text), name, css)
    # Some editor exports wrap a blank spacer in a legacy font and span.
    # Accept presentation-only attributes and whitespace, never active HTML.
    if prompt is None and re.fullmatch(
        r'<font(?: (?:color="#[0-9a-f]{6}"|face="[a-z ,_-]+"))*>'
        r'<span style="font-size: *[0-9]+px;?">(?:&nbsp;|\s)+</span></font>',
        q.raw_text.strip(),
        re.I,
    ):
        prompt = "\u00a0"
    content = None
    if prompt is None:
        content, rules = styled_prompt(q.raw_text, name)
        prompt = display(q.raw_text)
    question = QuestionImageClick(
        name,
        prompt,
        image,
        image_width=raw["Width"],
        image_height=raw["Height"],
        min_clicks=clicks if forced == "ON" else 0,
        required_region_groups=groups,
        max_clicks=clicks,
        regions=regions,
    )
    if content is not None:
        css[name] = rules
        prompts[name] = content
    return question
