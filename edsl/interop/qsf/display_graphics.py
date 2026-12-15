"""Map standalone Qualtrics library graphics to files in EDSL scenarios."""

from html import unescape
import re

from ...questions import SurveyMessage
from ...scenarios import FileStore
from .prompt_content import styled_prompt
from .questions import _static_message_content, display, static_message_text


def graphic_message(
    raw, name, graphics, fields, used, css, *, archived=False, prompts=None, graphic_captions=None,
):
    """Build the display-only message and bind its raster under a reusable field."""
    config = raw.get("Configuration") or {}
    visibility = raw.get("DataVisibility") or {}
    if (
        raw.get("SubSelector") not in ("WTXB", "WOTXB")
        or not isinstance(config, dict)
        or not isinstance(visibility, dict)
        or config.keys() - {"QuestionDescriptionOption", "IncludeDescription", "NumColumns"}
        # A single display image has no choice grid to lay out in columns.
        or ("NumColumns" in config and (
            not raw.get("Graphics") or raw.get("Choices") or raw.get("ChoiceOrder")
            or type(config["NumColumns"]) is not int or config["NumColumns"] < 1
        ))
        or config.get("IncludeDescription") not in (None, "ON", "OFF")
        or raw.get("Language")
        or raw.get("QuestionJS")
        or raw.get("Files")
        or any(visibility.values())
    ):
        raise ValueError("Graphic layout, file or visibility settings require review")
    graphic = raw.get("Graphics")
    # Unused graphic templates can have an authored text box without ever
    # having an image. Keep its exact caption in the separate question bank.
    # A live graphic or any evidence of a file still requires the real asset.
    if (
        archived and raw["SubSelector"] == "WTXB" and not graphic
        and not raw.get("Choices") and not raw.get("DisplayLogic")
        and "GraphicVersion" not in raw and _static_message_content(raw, allow_styled=True)
    ):
        text = raw.get("QuestionText") or ""
        caption = display(text)
        if not caption or any(token in caption for token in ("${", "{{", "{%", "{#")):
            raise ValueError("Archived graphic needs a static caption or an image")
        if "<" in text:
            if prompts is None:
                raise ValueError("Archived caption needs Humanize content")
            nodes, rules = styled_prompt(text, name)
            prompts[name] = nodes
            css[name] = rules
        return SurveyMessage(question_name=name, question_text=caption)
    # An unconfigured graphic-only element still occupies a survey position.
    # Qualtrics stores editor text even when the respondent text box is disabled.
    if (
        raw["SubSelector"] == "WOTXB"
        and not any(raw.get(k) for k in ("Graphics", "GraphicsDescription", "FilesDescription"))
        and (raw.get("QuestionText") or "").strip() in ("", "&nbsp;", "Click to write the question text")
    ):
        return SurveyMessage(question_name=name, question_text="\u00a0")
    if not isinstance(graphic, str) or not re.fullmatch(r"IM_[A-Za-z0-9]+", graphic):
        raise ValueError("A graphic display needs its source library image ID")
    key = (graphic, str(raw.get("GraphicVersion", "")))
    image = graphics.get(key, graphics.get(graphic))
    if not isinstance(image, FileStore) or image.mime_type not in (
        "image/png", "image/jpeg", "image/gif", "image/webp", "image/bmp",
    ) or not image.base64_string:
        raise ValueError(f"Supply a raster FileStore for graphic {graphic!r}")
    text = raw.get("QuestionText") or ""
    alt = unescape(raw.get("GraphicsDescription") or "")
    if any(mark in v for v in (alt, text) for mark in ("${", "{{", "{%", "{#")):
        raise ValueError("Graphic text contains a dynamic expression")
    caption = ""
    if raw["SubSelector"] == "WTXB" and display(text):
        if config.get("IncludeDescription") == "OFF":
            raise ValueError("Graphic with text has an ambiguous description setting")
        caption = static_message_text(raw, display(text), name, css)
        if caption is None:
            if prompts is None or graphic_captions is None:
                raise ValueError("Graphic caption requires layout translation")
            nodes, rules = styled_prompt(text, name)
            caption = display(text)
            if any(mark in caption for mark in ("${", "{{", "{%", "{#")):
                raise ValueError("Graphic caption contains a dynamic expression")
            prompts[name] = nodes
            css[name] = rules
            graphic_captions.add(name)
    field = bind_graphic(key, image, fields, used)
    alt = re.sub(r"([\\\[\]])", r"\\\1", " ".join(alt.split()))
    prompt = "![" + alt + "]({{ scenario." + field + " }})"
    if caption:
        prompt = caption + "\n\n" + prompt
    return SurveyMessage(question_name=name, question_text=prompt)


def bind_graphic(key, image, fields, used):
    """Share the same scenario field for repeated instances of a raster."""
    graphic, _ = key
    if key not in fields:
        base = f"qsf_graphic_{graphic}" + ("_" + key[1] if key[1] else "")
        base = re.sub(r"\W", "_", base)
        field = base
        index = 2
        while field in used:
            field = f"{base}_{index}"
            index += 1
        used.add(field)
        fields[key] = field, image
    field, _ = fields[key]
    return field
