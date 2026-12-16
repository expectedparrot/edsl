"""Map standalone Qualtrics library graphics to files in EDSL scenarios."""

from html import unescape
import re

from ...questions import SurveyMessage
from ...scenarios import FileStore
from .prompt_content import styled_prompt
from .questions import _static_message_content, display, static_message_text


def _raster(key, image):
    if not isinstance(image, FileStore) or image.mime_type not in (
        "image/png", "image/jpeg", "image/gif", "image/webp", "image/bmp",
    ) or not image.base64_string:
        raise ValueError(f"Supply a raster FileStore for graphic {key[0]!r}")
    return image


def _reference(field, alt):
    alt = re.sub(r"([\\\[\]])", r"\\\1", " ".join(alt.split()))
    return "![" + alt + "]({{ scenario." + field + " }})"


def graphic_prompt(text, name, graphics, fields, used, *, container=".edsl-question-text", passage=False):
    from .group_rank import _picture_attributes
    from .loops import graphic_from_url

    references = []

    def picture(attrs, tag):
        spec = _picture_attributes(attrs)
        key, image = graphic_from_url(graphics, attrs["src"])
        field = bind_graphic(key, _raster(key, image), fields, used)
        references.append((tag, _reference(field, spec.get("alt", ""))))
        return {"field": field, **spec}

    nodes, rules = styled_prompt(text, name, image=picture, graphic=True, container=container, passage=passage)
    if any(mark in display(text) for mark in ("${", "{{", "{%", "{#")):
        raise ValueError("Graphic caption contains a dynamic expression")
    for tag, reference in references:
        text = text.replace(tag, reference, 1)
    return display(text), nodes, rules, bool(references)


def reading_passage(compiler, raw, name):
    """Preserve an optional, zero-choice passage with its static pictures and links."""
    from .questions import is_static_choice_message

    text = raw["QuestionText"]
    # The actual markup is checked below. Keep every validation, visibility
    # and choice constraint, including stale editor copies that contain scripts.
    metadata = dict(raw, QuestionText="passage")
    for key in ("QuestionText_Unsafe", "QuestionText_Safe"):
        if metadata.get(key) == text:
            metadata.pop(key)
    if raw.get("Choices") not in ([], {}) or not is_static_choice_message(metadata):
        raise ValueError("Expected an optional reading passage without response slots")

    # Commit file bindings only after the whole fragment has been validated.
    fields = compiler.graphic_fields.copy()
    used = compiler.scenario_field_names | compiler.names
    body, nodes, rules, _ = graphic_prompt(text, name, compiler.graphics, fields, used, passage=True)
    if not body.strip():
        raise ValueError("Empty passage")
    # Model interviews see plain text. Retain a labelled reference destination
    # even when the surrounding text only says e.g. “read this article”.
    def links(parts):
        for node in parts:
            if isinstance(node, dict):
                if node["tag"] == "a":
                    yield node["href"]
                yield from links(node.get("children", []))

    body = "\n".join([body, *(url for url in dict.fromkeys(links(nodes)) if url not in body)])
    message = SurveyMessage(question_name=name, question_text=body)
    compiler.graphic_fields.update(fields)
    compiler.scenario_field_names.update(used)
    compiler.names.update(field for field, _ in fields.values())
    compiler.message_prompts[name] = nodes
    compiler.message_css[name] = rules
    return message


def _numeric_caption(text, numbers):
    """Protect generated answer references from literal Markdown escaping."""
    from .piping import PROMPT_FIELD
    from .static_messages import markdown_passage

    tokens = {}

    def mask(match):
        if not match[1] or match[0] not in numbers:
            return match[0]
        token = f"QsfCaptionNumber{len(tokens)}End"
        if token in unescape(text):
            raise ValueError("Ambiguous numeric caption")
        tokens[token] = "{{ " + numbers[match[0]] + ".answer }}"
        return token

    masked = PROMPT_FIELD.sub(mask, text)
    if not tokens or any(mark in unescape(masked) for mark in ("${", "{{", "{%", "{#")):
        raise ValueError("Unresolved expression in graphic caption")
    caption = markdown_passage(masked)
    if caption is None or any(caption.count(token) != 1 for token in tokens):
        raise ValueError("Numeric graphic caption requires simple inline formatting")
    for token, reference in tokens.items():
        caption = caption.replace(token, reference)
    return caption


def graphic_message(
    raw, name, graphics, fields, used, css, *, archived=False, prompts=None, graphic_captions=None, numbers=None,
):
    """Build the display-only message and bind its raster under a reusable field."""
    config = raw.get("Configuration") or {}
    visibility = raw.get("DataVisibility") or {}
    graphic = raw.get("Graphics")
    selector = raw.get("SubSelector")
    text = raw.get("QuestionText") or ""
    # An archived template has no respondent visibility to infer. Preserve
    # its text and its graphic together, retaining settings in graphic_source.
    if archived and graphic and selector is None and display(text):
        selector = "WTXB"
    template = archived and bool(graphic) and not raw.get("Choices")
    if (
        selector not in ("WTXB", "WOTXB")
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
        or (raw.get("Files") and not (
            template and isinstance(raw["Files"], str)
            and re.fullmatch(r"F_[A-Za-z0-9]+", raw["Files"])
        ))
        or any(visibility.values())
    ):
        raise ValueError("Graphic layout, file or visibility settings require review")
    inline = selector == "WTXB" and bool(re.search(r"<img\b", text, re.I))
    if inline and (raw.get("Choices") or raw.get("ChoiceOrder")):
        raise ValueError("Unexpected choices for a graphic caption")
    # Unused graphic templates can have an authored text box without ever
    # having an image. Keep its exact caption in the separate question bank.
    # A live graphic or any evidence of a file still requires the real asset.
    if (
        archived and selector == "WTXB" and not graphic and not inline
        and not raw.get("Choices") and not raw.get("DisplayLogic")
        and "GraphicVersion" not in raw and _static_message_content(raw, allow_styled=True)
    ):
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
        selector == "WOTXB"
        and not any(raw.get(k) for k in ("Graphics", "GraphicsDescription", "FilesDescription"))
        and (raw.get("QuestionText") or "").strip() in ("", "&nbsp;", "Click to write the question text")
    ):
        return SurveyMessage(question_name=name, question_text="\u00a0")
    # Only a self-contained image caption can stand on its own without
    # a trailing library graphic. Never substitute it for a missing file.
    if not graphic and not (
        inline and "GraphicVersion" not in raw and not raw.get("GraphicsDescription")
        and not raw.get("FilesDescription") and not raw.get("Files")
    ):
        raise ValueError("A graphic display needs its source library image ID")
    if graphic:
        if not isinstance(graphic, str) or not re.fullmatch(r"IM_[A-Za-z0-9]+", graphic):
            raise ValueError("Invalid graphic library image ID")
        key = graphic, str(raw.get("GraphicVersion", ""))
        image = _raster(key, graphics.get(key, graphics.get(graphic)))
    alt = unescape(raw.get("GraphicsDescription") or "")
    values = (alt,) if numbers and selector == "WTXB" else (alt, unescape(text))
    if any(mark in v for v in values for mark in ("${", "{{", "{%", "{#")):
        raise ValueError("Graphic text contains a dynamic expression")
    # Bind atomically so a later invalid image cannot leak a scenario field.
    pending, reserved = fields.copy(), used.copy()
    caption = ""
    nodes = None
    if selector == "WTXB" and display(text):
        if config.get("IncludeDescription") == "OFF" and not template:
            raise ValueError("Graphic with text has an ambiguous description setting")
        if numbers:
            caption = _numeric_caption(text, numbers)
        else:
            caption = None if inline else static_message_text(raw, display(text), name, css)
        if caption is None:
            if prompts is None or graphic_captions is None:
                raise ValueError("Graphic caption requires layout translation")
            caption, nodes, rules, has_images = graphic_prompt(text, name, graphics, pending, reserved)
            if inline and not has_images:
                raise ValueError("Missing inline graphic")
    parts = [caption] if caption else []
    if graphic:
        parts.append(_reference(bind_graphic(key, image, pending, reserved), alt))
    message = SurveyMessage(question_name=name, question_text="\n\n".join(parts))
    fields.update(pending)
    used.update(reserved)
    if nodes:
        prompts[name] = nodes
        css[name] = rules
        if graphic:
            graphic_captions.add(name)
    return message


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


def picture_form(compiler, question, raw):
    """Bind static library pictures to the original fields of a text-entry form."""
    from dataclasses import replace

    if raw.get("QuestionType") != "TE" or raw.get("Selector") != "FORM":
        return None
    choices = raw.get("Choices")
    if not isinstance(choices, dict) or not any(
        isinstance(c, dict) and c.get("Image") for c in choices.values()
    ):
        return None
    if not any(isinstance(c, dict) and isinstance(c.get("Image"), dict)
               and c["Image"].get("ImageLocation") for c in choices.values()):
        return None
    ids = [c.id for c in question.choices]
    if (
        len(ids) != len(choices) or set(ids) != set(choices)
        or not isinstance(raw.get("ChoiceOrder"), list) or list(map(str, raw["ChoiceOrder"])) != ids
        or any(raw.get(k) for k in ("DynamicChoices", "DynamicChoicesData", "CarryForwardChoices", "ChoiceDisplayLogic"))
        or any(not isinstance(entry, dict) for entry in choices.values())
        or any(token in question.raw_text for token in ("${", "{{", "{%", "{#"))
        or re.search(r"<(?:img|audio|iframe|object|video)\b", question.raw_text, re.I)
    ):
        raise ValueError("Picture forms require a static prompt and a complete list of fields")
    fields = compiler.graphic_fields.copy()
    used = compiler.scenario_field_names | compiler.names
    rows, labels = [], []
    for choice in question.choices:
        entry = choices[choice.id]
        image = entry.get("Image") or {}
        if (
            not isinstance(image, dict) or image.keys() - {"ImageLocation", "GraphicVersion", "Display"}
            or entry.get("DisplayLogic") or not isinstance(image.get("Display", ""), str)
            or re.search(r"<(?:img|audio|iframe|object|video)\b", str(choice.text), re.I)
            or any(token in str(choice.text) + image.get("Display", "") for token in ("${", "{{", "{%", "{#"))
        ):
            raise ValueError("Unsupported picture form field")
        label = display(choice.text)
        gid = image.get("ImageLocation")
        alt = display(image.get("Display", ""))
        if not gid:
            if alt or image.get("GraphicVersion"):
                raise ValueError("Missing picture form graphic ID")
            # An empty editor slot still has an answer key.
            label = label or f"[{choice.id}]"
            labels.append(replace(choice, text=label))
            rows.append([label])
            continue
        version = str(image.get("GraphicVersion", ""))
        if not isinstance(gid, str) or not re.fullmatch(r"IM_[a-zA-Z0-9]+", gid) or (
            version and not version.isdecimal()
        ):
            raise ValueError("Invalid picture form graphic ID or version")
        key = gid, version
        raster = compiler.graphics.get(key, compiler.graphics.get(gid))
        field = bind_graphic(key, _raster(key, raster), fields, used)
        description = alt or label or f"Field {choice.id}"
        node = dict(tag="img", field=field, alt=description)
        rows.append([label, node] if label else [node])
        labels.append(replace(choice, text="\n".join(filter(None, (label, _reference(field, description))))))
    return replace(question, choices=labels), rows, fields, used


def attach_picture_form(compiler, question, items, pictures):
    """Render the heading once on the grouped human page and retain it in each model prompt."""
    _, rows, fields, used = pictures
    compiler.graphic_fields.update(fields)
    compiler.scenario_field_names.update(used)
    compiler.names.update(field for field, _ in fields.values())
    first = items[0].question_name
    if display(question.raw_text):
        try:
            heading, css = styled_prompt(question.raw_text, first)
        except ValueError:
            heading = [display(question.raw_text)]
        else:
            compiler.message_css[first] = css
        rows[0] = [*heading, {"tag": "br"}, *rows[0]]
    for item, nodes in zip(items, rows, strict=True):
        compiler.message_prompts[item.question_name] = nodes
