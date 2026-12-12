"""Translate a Qualtrics Heat Map with a supplied raster stimulus."""

from ...questions import QuestionImageClick
from .prompt_content import styled_prompt
from .questions import display, static_message_text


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
    if validation.get("Type") not in (None, "None") or validation.get(
        "ForceResponseType"
    ) not in (None, "ON", "OFF"):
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
    if forced not in ("ON", "OFF") or (forced == "ON" and clicks > 1):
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
        min_clicks=int(forced == "ON"),
        max_clicks=clicks,
        regions=regions,
    )
    if content is not None:
        css[name] = rules
        prompts[name] = content
    return question
