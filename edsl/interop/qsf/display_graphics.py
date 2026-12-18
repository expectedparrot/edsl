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


def _with_links(body, nodes):
    def links(parts):
        for node in parts:
            if isinstance(node, dict):
                if node["tag"] == "a":
                    yield node["href"]
                yield from links(node.get("children", []))

    return "\n".join([body, *(url for url in dict.fromkeys(links(nodes)) if url not in body)])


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

    return bound_passage(compiler, text, name)


def editor_passage(raw):
    """A deleted display may retain one recoverable draft behind a blank prompt."""
    from .questions import _static_message_settings, empty_formatting

    draft = raw.get("QuestionText_Unsafe")
    text = raw.get("QuestionText")
    if (
        raw.get("QuestionType") == "DB" and raw.get("Selector") in ("TB", "PTB")
        and isinstance(text, str) and text and empty_formatting(text)
        and isinstance(draft, str) and display(draft)
        and not raw.get("QuestionText_Safe") and not raw.get("DisplayLogic")
        and not raw.get("Choices") and not raw.get("SubSelector")
        and _static_message_settings(raw)
    ):
        return draft


def fixed_graphic_text(compiler, source, compiled):
    """Resolve only literal text slots, never attributes or other templates."""
    from .piping import PROMPT_FIELD
    from .loops import has_graphic

    if not isinstance(source, str) or not has_graphic(compiler.graphics, source):
        return None
    if source != compiled:
        replacements = {}
        for match in PROMPT_FIELD.finditer(source):
            key = match[1]
            if not key:
                continue
            name, domain = compiler.fields.get(key, (None, set()))
            if (
                len(domain) != 1 or compiler.guaranteed_field_domains.get(key) != domain
                or compiler.writers[key] != 1
                or not any(step.get("kind") == "literal_write" and step["fields"].get(key) == name
                           for step in compiler.assignments)
            ):
                return None
            value, = domain
            if not isinstance(value, str) or re.search(r"[<>&{}]", value):
                return None
            replacements[key] = ("{{ " + name + ".answer }}", value)
        def resolve(index):
            return PROMPT_FIELD.sub(
                lambda m: replacements[m[1]][index] if m[1] else m[0], source
            )
        if resolve(0) != compiled:
            return None
        source = resolve(1)
    # The editor sometimes leaves a hidden nonbreaking space between spans.
    return source.replace('<span style="display: none;">&nbsp;</span>', '')


def bound_passage(compiler, text, name):
    # Commit file bindings only after the whole fragment has been validated.
    fields = compiler.graphic_fields.copy()
    used = compiler.scenario_field_names | compiler.names
    body, nodes, rules, _ = graphic_prompt(text, name, compiler.graphics, fields, used, passage=True)
    if not body.strip():
        raise ValueError("Empty passage")
    # Model interviews see plain text. Retain a labelled reference destination
    # even when the surrounding text only says e.g. “read this article”.
    body = _with_links(body, nodes)
    message = SurveyMessage(question_name=name, question_text=body)
    compiler.graphic_fields.update(fields)
    compiler.scenario_field_names.update(used)
    compiler.names.update(field for field, _ in fields.values())
    compiler.message_prompts[name] = nodes
    compiler.message_css[name] = rules
    return message


def slider_feedback(compiler, text, name, answers):
    """Render submitted row values before an illustration in a display question."""
    from .piping import _TEXT, SliderValues
    from .static_messages import render_styled_passage, styled_passage

    prefix = "QsfSliderFeedback"
    if prefix in unescape(text):
        return None
    slots = {}

    def mask(match):
        binding = answers.get(match.groups())
        if match[2] != "ChoiceNumericEntryValue" or not isinstance(binding, SliderValues):
            return match[0]
        key = f"{prefix}{len(slots)}End"
        slots[key] = binding.expression()
        return key

    masked = _TEXT.sub(mask, text)
    if not slots:
        return None
    fields = compiler.graphic_fields.copy()
    used = compiler.scenario_field_names | compiler.names
    # Validate the full fragment, including attributes and graphic source,
    # before turning the text portions into independently rendered Markdown.
    _, nodes, _, _ = graphic_prompt(masked, name, compiler.graphics, fields, used)

    def pictures(parts):
        for part in parts:
            if isinstance(part, dict):
                if part["tag"] == "img":
                    yield part
                yield from pictures(part.get("children", []))

    image, = pictures(nodes)
    marked, count = re.subn(r"<img\b[^>]*>", prefix + "Image", masked, flags=re.I)
    lines = styled_passage(marked, allow_indent=True)
    if count != 1 or not lines:
        raise ValueError("Slider feedback needs one separate picture")
    pos, = [i for i, line in enumerate(lines) if line.text.strip() == prefix + "Image"]
    before, after = lines[:pos], lines[pos + 1:]
    if not before or lines[pos].style.keys() - {"text-align"}:
        raise ValueError("Unsupported feedback picture layout")
    block = ".edsl-survey-message-question > div > div"
    body, styles = render_styled_passage(
        name, before, container=block + ":first-child > .edsl-question-text"
    )
    for token, value in slots.items():
        if body.count(token) != 1:
            raise ValueError("Slider values must precede the feedback picture")
        body = body.replace(token, value)
    pieces = [body, _reference(image["field"], image.get("alt", ""))]
    # Coopr resolves the file into a separate block between the two text
    # blocks. Numbered paragraph styles start over in the second block.
    css = [styles]
    root = f'.edsl-survey-item[data-question-name="{name}"]'
    layout = ["max-width: 100%", "height: auto"]
    if image.get("width"):
        layout.append(f"width: {image['width']}px")
    if image.get("height"):
        if image.get("width"):
            layout.append(f"aspect-ratio: {image['width']} / {image['height']}")
        else:
            layout.append(f"max-height: {image['height']}px")
    alignment = lines[pos].style.get("text-align", "left")
    if alignment == "center":
        layout.append("margin-inline: auto")
    elif alignment == "right":
        layout.append("margin-left: auto")
    elif alignment != "left":
        raise ValueError("Unsupported feedback alignment")
    css.append(root + " .edsl-question-image { " + "; ".join(layout) + "; }")
    if after:
        footer, styles = render_styled_passage(
            name, after, container=block + ":last-child > .edsl-question-text"
        )
        pieces.append(footer)
        css.append(styles)
    message = SurveyMessage(question_name=name, question_text="\n\n".join(pieces))
    compiler.graphic_fields.update(fields)
    compiler.scenario_field_names.update(used)
    compiler.names.update(field for field, _ in fields.values())
    compiler.message_css[name] = "\n".join(css)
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


def _document_message(raw, name, graphics, fields, used):
    """Keep an attached library document as a file, never as an image URL."""
    from .questions import _static_message_settings

    key = raw["Files"]
    label = raw.get("FilesDescription") or key
    metadata = {k: v for k, v in raw.items() if k not in ("Files", "FilesDescription")}
    if (
        not isinstance(key, str) or not re.fullmatch(r"F_[A-Za-z0-9]+", key)
        or not isinstance(label, str) or not label.strip()
        or any(mark in label for mark in ("<", ">", "{", "}", "\n", "\r"))
        or not _static_message_settings(metadata)
        or raw.get("Choices") or raw.get("DisplayLogic")
        or any(
            not isinstance(value, str) or value.strip() not in ("", "&nbsp;", "Click to write the question text")
            for value in (raw.get(k) or "" for k in ("QuestionText", "QuestionText_Safe", "QuestionText_Unsafe"))
        )
    ):
        raise ValueError("Document display requires one static attachment")
    file = graphics.get(key)
    types = {
        "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "pdf": "application/pdf",
    }
    if (
        not isinstance(file, FileStore) or not file.base64_string
        or file.suffix not in types or file.mime_type != types[file.suffix]
    ):
        raise ValueError(f"Supply the original DOCX or PDF FileStore for {key}")
    field = bind_graphic((key, ""), file, fields, used)
    escaped = re.sub(r"([\\`*_{}\[\]()#+.!|~-])", r"\\\1", label)
    return SurveyMessage(question_name=name, question_text=escaped + "\n\n{{ scenario." + field + " }}")


def _graphic_with_file(raw):
    """A graphic with an enabled text box can retain a prior file selection.

    Only infer graphic mode for a static library image with the file
    description disabled and no separate link or download behavior.
    """
    from .questions import _static_message_settings

    config = raw.get("Configuration")
    if (
        raw.get("SubSelector") != "WTXB" or not raw.get("Graphics")
        or not isinstance(config, dict) or config.get("IncludeDescription") != "OFF"
        or not isinstance(raw.get("Files"), str)
        or not re.fullmatch(r"F_[A-Za-z0-9]+", raw["Files"])
        or not isinstance(raw.get("FilesDescription", ""), str)
        or raw.get("Choices") or raw.get("ChoiceOrder")
        or (raw.get("QuestionText_Safe") and raw["QuestionText_Safe"] != raw.get("QuestionText"))
        or not isinstance(raw.get("QuestionText_Unsafe", ""), str)
    ):
        return False
    metadata = {k: v for k, v in raw.items() if k not in (
        "Graphics", "GraphicsDescription", "GraphicVersion", "Files", "FilesDescription",
    )}
    metadata["Configuration"] = {k: v for k, v in config.items() if k != "IncludeDescription"}
    return _static_message_settings(metadata)


def archived_graphic_link(raw):
    """Recover a label when an archived caption has prose in the URL host."""
    if (
        raw.get("SubSelector") != "WTXB" or not raw.get("Graphics")
        or not isinstance(raw.get("QuestionText"), str)
        or raw.get("Choices") or raw.get("ChoiceOrder") or raw.get("Files")
        or raw.get("DisplayLogic") or raw.get("Language")
        or any(raw.get(k) and raw[k] != raw.get("QuestionText")
               for k in ("QuestionText_Safe", "QuestionText_Unsafe"))
    ):
        return None
    # Only a single, plain label is recoverable. A valid host followed by
    # a malformed path may be repairable and still needs manual review.
    text = raw["QuestionText"].strip()
    wrapper = re.fullmatch(r'<div(?: style="text-align:\s*left;?")?>\s*(.*?)\s*</div>', text, re.S)
    match = re.fullmatch(
        r'<a href="(https?://[\w.,%!() -]+)"(?: target="_blank")?>([\w -]+)</a>',
        wrapper[1] if wrapper else text,
    )
    if match and " " in match[1].strip() and match[2].strip():
        return {"href": match[1], "label": match[2]}
    return None


def translated_caption(text, name):
    """Compile static caption text separately from the shared library graphic."""
    caption = display(text) if isinstance(text, str) else ""
    if not caption or any(
        marker in content for content in (caption, unescape(text)) for marker in ("${", "{{", "{%", "{#")
    ):
        raise ValueError("Expected a static translated graphic caption")
    nodes, rules = styled_prompt(text, name, translated_caption=True)
    return caption, nodes, rules


def _translated_graphic(raw, name, language):
    variants = raw["Language"]
    if (
        not isinstance(language, str) or not language or not isinstance(variants, dict)
        or raw.get("SubSelector") != "WTXB"
        or any(raw.get(k) for k in ("Files", "DisplayLogic", "InPageDisplayLogic", "ChoiceOrder"))
        or (raw.get("Configuration") or {}).get("IncludeDescription") == "OFF"
    ):
        raise ValueError("Ambiguous translated caption settings")
    seen = {language.casefold()}
    for code, variant in variants.items():
        if (
            not isinstance(code, str) or not re.fullmatch(r"[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*", code)
            or code.casefold() in seen or not isinstance(variant, dict) or set(variant) != {"QuestionText"}
        ):
            raise ValueError("Expected one alternate caption per language")
        seen.add(code.casefold())
        translated_caption(variant["QuestionText"], name)
    return translated_caption(raw.get("QuestionText"), name)


def graphic_message(
    raw, name, graphics, fields, used, css, *, archived=False, prompts=None, graphic_captions=None, numbers=None, primary_language=None,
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
        selector == "WOTXB" and raw.get("Files") and not graphic
        and "GraphicVersion" not in raw and not raw.get("GraphicsDescription")
    ):
        return _document_message(raw, name, graphics, fields, used)
    retained_file = not archived and bool(raw.get("Files")) and _graphic_with_file(raw)
    languages = raw.get("Language")
    identical = (
        template and isinstance(languages, dict)
        and all(copy == {"QuestionText": text} for copy in languages.values())
    )
    if (
        selector not in ("WTXB", "WOTXB")
        or not isinstance(config, dict)
        or not isinstance(visibility, dict)
        or config.keys() - {"QuestionDescriptionOption", "IncludeDescription", "NumColumns", "TextPosition"}
        or config.get("TextPosition", "inline") != "inline"
        # A single display image has no choice grid to lay out in columns.
        or ("NumColumns" in config and (
            not raw.get("Graphics") or raw.get("Choices") or raw.get("ChoiceOrder")
            or type(config["NumColumns"]) is not int or config["NumColumns"] < 1
        ))
        or config.get("IncludeDescription") not in (None, "ON", "OFF")
        or (languages and not identical and (
            not graphic or raw.get("Choices") or numbers or prompts is None or graphic_captions is None
        ))
        or raw.get("QuestionJS")
        or (raw.get("Files") and not retained_file and not (
            template and isinstance(raw["Files"], str)
            and re.fullmatch(r"F_[A-Za-z0-9]+", raw["Files"])
        ))
        or any(visibility.values())
    ):
        raise ValueError("Graphic layout, file or visibility settings require review")
    if languages and not identical and (selector != "WTXB" or not display(text)):
        raise ValueError("Translations require a visible graphic caption")
    # A discarded graphic-only template can store its only picture in
    # the editor fragment. Never expose that disabled box on a live page.
    if (
        archived and selector == "WOTXB" and not graphic and not raw.get("Files")
        and not raw.get("DisplayLogic") and re.search(r"<img\b", text, re.I)
        and not display(re.sub(r"<img\b[^>]*>", "", text, flags=re.I))
    ):
        selector = "WTXB"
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
    # The editor can retain a different earlier revision alongside the
    # archived caption. Validate each and keep the current text as the prompt.
    if (
        archived and selector == "WTXB" and not graphic and not inline and "GraphicVersion" not in raw
        and not raw.get("DisplayLogic") and not raw.get("Choices")
        and not raw.get("GraphicsDescription") and not raw.get("FilesDescription")
        and display(text) and text.strip() != "Click to write the question text"
    ):
        from .questions import _static_message_settings

        if not _static_message_settings(raw) or prompts is None:
            raise ValueError("Unsupported archived graphic text settings")
        for key in ("QuestionText_Safe", "QuestionText_Unsafe", "QuestionText"):
            copy = raw.get(key)
            if copy:
                if not isinstance(copy, str):
                    raise ValueError("Invalid graphic editor text")
                nodes, rules = styled_prompt(copy, name, graphic=True)
        prompts[name] = nodes
        css[name] = rules
        return SurveyMessage(question_name=name, question_text=display(text))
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
        if config.get("IncludeDescription") == "OFF" and not (template or retained_file):
            raise ValueError("Graphic with text has an ambiguous description setting")
        if languages and not identical:
            caption, nodes, rules = _translated_graphic(raw, name, primary_language)
        elif archived and (broken := archived_graphic_link(raw)):
            caption = broken["label"]
        elif numbers:
            caption = _numeric_caption(text, numbers)
        else:
            caption = None if inline else static_message_text(raw, display(text), name, css)
        if caption is None:
            if prompts is None or graphic_captions is None:
                raise ValueError("Graphic caption requires layout translation")
            caption, nodes, rules, has_images = graphic_prompt(
                text, name, graphics, pending, reserved, passage=bool(re.search(r"<a\b", text, re.I))
            )
            if inline and not has_images:
                raise ValueError("Missing inline graphic")
            caption = _with_links(caption, nodes)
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
        prefix = "qsf_file" if graphic.startswith("F_") else "qsf_graphic"
        base = f"{prefix}_{graphic}" + ("_" + key[1] if key[1] else "")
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


def matrix_summary(compiler, text, name, answers):
    """One illustration followed by a row of named groups of submitted matrix rows."""
    from .piping import _ACTIVE, _TEXT, MatrixSelection, pipe_text

    layout = re.fullmatch(
        r"(.*?)(<img\b[^>]*>)\s*<table\b[^>]*>\s*(?:<tbody>\s*)?<tr>\s*"
        r"(.*?)</tr>\s*(?:</tbody>\s*)?</table>\s*(?:<em>\s*</em>)?\s*",
        text, re.I | re.S,
    )
    if (not layout or _ACTIVE.search(unescape(text))
            or re.search(r"(?:colspan|rowspan|hidden|display\s*:\s*none|visibility\s*:)", text, re.I)
            or any(mark in unescape(text) for mark in ("{{", "{%", "{#", "$e{"))
            or re.search(r"<(?!/?(?:div|span|br|strong|em|td)\b)", layout[3], re.I)
            or re.search(r"<[^>]*\$\{", text)
            or len(re.findall(r"<img\b", text, re.I)) != 1):
        raise ValueError("Expected a single picture and a simple matrix summary table")
    fields = compiler.graphic_fields.copy()
    used = compiler.scenario_field_names | compiler.names
    intro, _, _, _ = graphic_prompt(layout[1], name, compiler.graphics, fields, used)
    image, _, _, found = graphic_prompt(layout[2], name, compiler.graphics, fields, used)
    if not found:
        raise ValueError("Expected a matrix summary picture")
    headings, cells = [], []
    cells_pattern = re.compile(r"<td\b[^>]*>(.*?)</td>\s*", re.I | re.S)
    if cells_pattern.sub("", layout[3]):
        raise ValueError("Unexpected content between matrix summary cells")
    for part in cells_pattern.findall(layout[3]):
        heading, _, body = display(part).partition("\n")
        slots = [answers.get(m.groups()) for m in _TEXT.finditer(body)]
        if (not heading or "|" in display(part) or "${" in heading or not slots
                or body.count("${") != len(slots)
                or any(not isinstance(s, MatrixSelection)
                       or any(re.search(r"[|\r\n]", row) for row in s.rows) for s in slots)):
            raise ValueError("Expected labeled groups of matrix choices")
        headings.append(heading)
        cells.append(pipe_text(" ".join(body.splitlines()), answers, prompt=True))
    if not cells or len(cells) != len(re.findall(r"<td\b", text, re.I)):
        raise ValueError("Incomplete matrix summary table")
    table = "\n".join("| " + " | ".join(row) + " |" for row in (headings, ["---"] * len(cells), cells))
    message = SurveyMessage(question_name=name, question_text="\n\n".join([intro, image, table]))
    compiler.graphic_fields.update(fields)
    compiler.scenario_field_names.update(used)
    compiler.names.update(field for field, _ in fields.values())
    return message
