"""Map Qualtrics sliders and graphic ratings to Humanize range controls."""

from dataclasses import replace
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import re

from .choices import simple_order, static_row_layout

from .questions import display
from .prompt_content import styled_prompt


def carried_slider_rows(question, raw, questions, definitions, *, archived):
    """Expand an unfiltered choice bank independently of the parent's answer."""
    dynamic = raw.get("DynamicChoices")
    if (
        raw.get("Selector") not in ("HSLIDER", "HBAR")
        or not isinstance(dynamic, dict)
        or dynamic.keys() - {"Type", "DynamicType", "Locator", "Description"}
        or dynamic.get("Type") != "Dynamic" or dynamic.get("DynamicType") != "ChoiceGroup"
        or any(raw.get(k) for k in (
            "Choices", "ChoiceOrder", "ChoiceDisplayLogic", "DynamicChoicesData",
            "DynamicAnswers", "DynamicAnswersData", "DefaultChoices", "ChoiceGroups",
        ))
        or (raw.get("Randomization") and not any(
            simple_order(raw["Randomization"], kind) for kind in ("All", "None")
        ))
    ):
        return None
    match = re.fullmatch(r"q://([^/{}]+)/ChoiceGroup/AllChoices\?displayLogic=0", str(dynamic.get("Locator")))
    if not match or match[1] == question.id or match[1] not in questions:
        return None
    parent = definitions.get(match[1], {})
    cells = parent.get("Choices")
    choices = questions[match[1]].choices
    ids = [c.id for c in choices]
    if (
        parent.get("QuestionType") not in ("Slider", "MC")
        or parent.get("DynamicChoices") or parent.get("Language")
        or not cells or not isinstance(cells, dict)
        or not isinstance(parent.get("ChoiceOrder"), list)
        or ids != list(map(str, parent["ChoiceOrder"]))
        or len(ids) != len(set(ids)) or set(ids) != set(cells)
        or any(not isinstance(c, dict) or set(c) != {"Display"} for c in cells.values())
        or any(
            not isinstance(c.text, str) or not display(c.text)
            or re.search(r"<(?:img|iframe|script|audio|video|object)\b", c.text, re.I)
            for c in choices
        )
    ):
        return None
    # Labels on archived controls can be supplied as scenario inputs.
    # A live field may instead be a positioned write in the survey flow.
    fields = set()
    for choice in choices:
        text = display(choice.text)
        if archived:
            fields.update(_ROW_FIELD.findall(text))
            text = _ROW_FIELD.sub("", text)
        if "${" in text:
            return None
    return match[1], [replace(c, id="x" + c.id, recode=None, export_tag=None) for c in choices], sorted(fields)


_ROW_FIELD = re.compile(r"\$\{e://Field/([a-zA-Z_][a-zA-Z_0-9]*)\}")


def archived_slider_label(choice):
    return replace(choice, text=_ROW_FIELD.sub(
        lambda m: "{{ scenario[" + repr(m[1]) + "] | verbatim }}", choice.text
    ))


def slider_labels(captions, name):
    labels, rules = [], []
    for index, caption in enumerate(captions, start=1):
        if not isinstance(caption, str) or any(mark in caption for mark in ("${", "{{", "{%", "{#")):
            raise ValueError("Dynamic slider label requires review")
        lines = re.split(r"<br\s*/?>", caption, flags=re.I)
        if any("<" in line for line in lines):
            nodes, css = styled_prompt(caption, name, caption_index=index)
            labels.append(nodes)
            rules.append(css)
        else:
            labels.append("\n".join(display(line) for line in lines))
    return labels, "\n".join(rules)


def slider_row_pool(q, raw):
    """Return the row IDs that may trade slots in this expanded question."""
    if (
        raw.get("Selector") not in ("HSLIDER", "HBAR")
        or not q.choices
        or not isinstance(raw.get("Randomization"), dict)
        or raw["Randomization"].get("Type") not in ("All", "Advanced")
    ):
        return None
    layout = static_row_layout(q, raw)
    if layout is None:
        return None
    slots, fixed = layout
    ids = [choice.id for choice in q.choices]
    if len(slots) != len(ids) or any(
        slot != cid for slot, cid in zip(slots, ids) if slot in fixed
    ):
        return None
    return [cid for cid in ids if cid not in fixed]


def star_slider(raw):
    """Discard dormant horizontal-slider bounds and grid settings on whole stars."""
    config = raw["Configuration"]
    if not isinstance(config, dict):
        raise ValueError("Missing star rating settings")
    count = config.get("StarCount")
    if (
        config.get("StarType") != "discrete"
        or type(count) is not int or not 1 <= count <= 100
        or type(config.get("ShowValue", True)) is not bool
        or any(config.get(key) for key in ("CustomStart", "NotApplicable", "SnapToGrid"))
        or any(raw.get(key) for key in (
            "DefaultChoices", "Labels", "ChoiceDisplayLogic", "DynamicChoices",
            "RecodeValues", "GradingData",
        ))
        or (raw.get("Randomization") and not simple_order(raw["Randomization"], "None"))
    ):
        raise ValueError("Unsupported star rating settings")
    return dict(raw, Configuration={
        "CSSliderMin": 0, "CSSliderMax": count, "ShowValue": config.get("ShowValue", True),
    })


def rounded_slider_ticks(low, high, grid, unit):
    """Match the source widget's binary64 interpolation followed by toFixed."""
    # A QSF can supply an arbitrary count. Bound the size of an explicit table.
    if not 1 <= grid <= 10000 or low % unit or high % unit:
        return None
    minimum, maximum = float(low), float(high)
    if max(abs(minimum), abs(maximum)) >= 1e21:
        return None
    ticks = []
    for index in range(grid + 1):
        point = index / grid * (maximum - minimum) + minimum
        rounded = Decimal.from_float(point).quantize(unit, rounding=ROUND_HALF_UP)
        if Decimal(str(float(rounded))) != rounded:
            return None
        ticks.append(float(rounded) if rounded else 0.0)
    if Decimal(str(ticks[0])) != low or Decimal(str(ticks[-1])) != high:
        return None
    return ticks


def slider_settings(raw, question, items, message_css, *, row_pool=None):
    if (
        raw.get("Selector") not in ("HSLIDER", "HBAR", "STAR")
        or not items
        or len(items) != len(question.choices)
        or raw.get("ChoiceDisplayLogic")
        or (
            raw.get("Randomization")
            and row_pool is None
            and not simple_order(raw["Randomization"], "None")
            and not (len(items) == 1 and simple_order(raw["Randomization"], "All"))
        )
    ):
        return {}
    config = raw.get("Configuration") or {}
    labels = raw.get("Labels") or {}
    if not isinstance(labels, dict):
        return {}
    # The editor can retain a disabled NA label. It is never a scale tick.
    enabled = config.get("NotApplicable", False)
    if type(enabled) is not bool or ("NA" in labels and "NotApplicable" not in config):
        return {}
    na_label = None
    if enabled:
        entry = labels.get("NA", {})
        if not isinstance(entry, dict) or entry.keys() - {"Display"}:
            return {}
        text = entry.get("Display", config.get("NotApplicableText", "Not Applicable"))
        if (
            not isinstance(text, str) or not text.strip()
            or any(token in text for token in ("<", "${", "{{", "{%", "{#"))
            or config.get("NotApplicableText", text) != text
        ):
            return {}
        na_label = display(text)
        if not na_label:
            return {}
    labels = {k: v for k, v in labels.items() if k != "NA"}
    try:
        captions = [labels[k]["Display"] for k in sorted(labels, key=int)]
        low, high = (Decimal(str(config[k])) for k in ("CSSliderMin", "CSSliderMax"))
        decimals = int(str(config.get("NumDecimals", 0)))
        grid = int(str(config.get("GridLines", 0)))
        if not (
            low.is_finite()
            and high.is_finite()
            and high > low
            and 0 <= decimals <= 15
            and grid >= 0
        ):
            return {}
        unit = Decimal(1).scaleb(-decimals)
        step = (high - low) / grid if grid and config.get("SnapToGrid") else unit
        ticks = None
        if step % unit:
            if raw["Selector"] != "HSLIDER" or config.get("SnapToGrid") is not True:
                return {}
            ticks = rounded_slider_ticks(low, high, grid, unit)
            if ticks is None:
                return {}
            step = unit
        if (high - low) % step or (step != unit and low % unit):
            return {}
        base = dict(type="slider", min=float(low), max=float(high), step=float(step))
        if ticks is not None:
            base["tick_values"] = ticks
        if raw["Selector"] == "HBAR":
            base["appearance"] = "bar"
        elif raw["Selector"] == "STAR":
            base["appearance"] = "stars"
        if grid:
            base["grid_intervals"] = grid
        if config.get("CenterLabels") and len(captions) > 1:
            base["center_labels"] = True
        if config.get("ShowValue") is False:
            base["show_value"] = False
        required = bool(question.validation and question.validation.force_response)
        defaults = raw.get("DefaultChoices") or {}
        if not isinstance(defaults, dict):
            return {}
        # Qualtrics can retain empty arrays even for deleted row IDs.
        defaults = {key: entry for key, entry in defaults.items() if entry != []}
        if defaults.keys() - {choice.id for choice in question.choices}:
            return {}
        positions = config.get("SliderStartPositions") if config.get("CustomStart") else None
        if positions is not None and not isinstance(positions, dict):
            return {}
        result, styles = {}, {}
        for choice, item in zip(question.choices, items):
            fmt = base.copy()
            if len(items) == 1 and not display(question.raw_text) and not display(choice.text):
                fmt["show_prompt"] = False
            if positions is not None and choice.id not in positions:
                # In a partial table the visible handle stays at the minimum
                # while the native range starts halfway along the track.
                # With no table at all both start at the minimum.
                if ticks is not None or choice.id in defaults or (high - low) % (2 * step):
                    return {}
                fmt["keyboard_start"] = "midpoint"
            elif positions is not None:
                start = Decimal(str(positions[choice.id]))
                position = low + (high - low) * start
                if not 0 <= start <= 1:
                    return {}
                if ticks is not None:
                    # An unsubmitted start must identify one exact thumb slot.
                    if start * grid % 1 or ticks.count(float(position)) != 1:
                        return {}
                    if ticks[int(start * grid)] != float(position):
                        return {}
                if step != unit:
                    # The source keeps the authored thumb fraction but exposes a
                    # value at the configured decimal precision. A position that
                    # rounds unambiguously to a selectable tick needs no answer.
                    remainder = (position - low) % step
                    if min(remainder, step - remainder) * 2 >= unit:
                        return {}
                fmt["initial_position"] = float(position)
            if choice.id in defaults:
                entry = defaults[choice.id]
                if not isinstance(entry, dict) or set(entry) != {"Value"}:
                    return {}
                value = Decimal(str(entry["Value"]))
                if not value.is_finite() or not low <= value <= high or (value - low) % step:
                    return {}
                if ticks is not None and float(value) not in ticks:
                    return {}
                # HSLIDER initializes the handle, then applies the saved
                # choice value. Zero is a selected answer even when the
                # initial fraction points to a negative lower bound.
                if (
                    raw["Selector"] != "HSLIDER" and "initial_position" in fmt
                    and abs(position - value) > step / 2
                ):
                    return {}
                fmt["default_value"] = float(value)
            if captions:
                fmt["labels"], rules = slider_labels(captions, item.question_name)
                if rules:
                    styles[item.question_name] = rules
            result[item.question_name] = {"format": fmt, "optional": not required}
        for item in items:
            item.max_decimal_places = decimals
            if na_label is not None:
                item.not_applicable_label = na_label
            if ticks is not None:
                item.allowed_values = list(dict.fromkeys(ticks))
            if step != unit:
                item.step = float(step)
            value = result[item.question_name]["format"].get("default_value")
            if value is not None:
                item.question_presentation = (
                    str(item.question_presentation) + f"\nThe initially selected value is {value}."
                )
        message_css.update(styles)
        return result
    except (KeyError, TypeError, ValueError, InvalidOperation):
        return {}


def graphic_rating(raw, question, name, fields, used, message_css):
    """Translate a graphic rating with a known numeric tick sequence."""
    import base64
    from hashlib import sha256

    from ...questions import QuestionNumerical
    from ...scenarios import FileStore
    from .display_graphics import bind_graphic

    choices = raw.get("Choices")
    config = raw.get("Configuration") or {}
    validation = raw.get("Validation") or {}
    settings = validation.get("Settings", {}) if isinstance(validation, dict) else None
    visibility = raw.get("DataVisibility") or {}
    scale = raw.get("Scale")
    direction = raw.get("Direction")
    selector = raw.get("Selector")
    if (
        raw.get("Category") == "Bars" and isinstance(choices, dict)
        and len(choices) in (5, 7, 9)
        and scale in (f"Bar{len(choices)}", f"Bar{len(choices)}Text")
        and direction in (None, "vertical", "horizontal")
    ):
        low, high = 1, len(choices)
        ticks = [choices.get(str(i)) for i in range(low, high + 1)]
        if direction is None and scale.endswith("Text"):
            # Some exports omit Direction. Require explicit endpoint cues.
            text = display(question.raw_text)
            if not (
                re.search(rf"\btop\b[^.!?\n]{{0,60}}\({high}\)", text, re.I)
                and re.search(r"\bbottom\b[^.!?\n]{0,60}\(1\)", text, re.I)
            ):
                raise ValueError("Ambiguous graphic bar direction")
            direction = "vertical"
        appearance = "vertical_bar" if direction == "vertical" else "bar"
    elif (
        raw.get("Category") == "Bars" and scale == "Bar9Text_Legos"
        and direction == "vertical" and isinstance(choices, list) and len(choices) == 11
    ):
        low, high, appearance = 0, 10, "stacked_bar"
        ticks = choices
    elif (
        raw.get("Category") == "Gauges" and scale in ("Thermometer", "TenGauge")
        and isinstance(choices, list) and len(choices) == 11
    ):
        low, high = 0, 10
        appearance = "thermometer" if scale == "Thermometer" else "gauge"
        ticks = choices
    else:
        raise ValueError("Unsupported graphic scale or tick count")
    if (
        selector not in ("TA", "TL", "TRight")
        or (selector != "TA" and appearance not in ("vertical_bar", "stacked_bar", "thermometer"))
        or not isinstance(config, dict)
        or config.keys() - {"QuestionDescriptionOption"}
        or not isinstance(settings, dict)
        or validation.keys() - {"Settings"}
        or settings.keys() - {"ForceResponse", "ForceResponseType", "Type"}
        or settings.get("Type") not in (None, "None")
        or any(
            settings.get(key) not in (None, "OFF", "ON", "RequestResponse")
            for key in ("ForceResponse", "ForceResponseType")
        )
        or not isinstance(visibility, dict)
        or any(visibility.values())
        or any(
            raw.get(k)
            for k in (
                "DefaultChoices",
                "ChoiceOrder",
                "ChoiceDisplayLogic",
                "Randomization",
                "Language",
                "QuestionJS",
                "DynamicChoices",
                "GradingData",
            )
        )
    ):
        raise ValueError("Graphic scale or scoring requires review")
    recodes = raw.get("RecodeValues")
    if recodes and (
        not isinstance(choices, dict) or not isinstance(recodes, dict)
        or recodes.keys() != choices.keys()
        or any(str(value) != key for key, value in recodes.items())
    ):
        raise ValueError("Nonidentity or partial graphic rating recodes")
    for i, tick in enumerate(ticks, start=low):
        if (
            not isinstance(tick, dict)
            or set(tick) != {"Display"}
            or str(tick["Display"]) != str(i)
        ):
            raise ValueError("Graphic bar must have consecutive numeric ticks")

    prompt = question.raw_text
    if any(marker in prompt for marker in ("${", "{{", "{%", "{#")):
        raise ValueError("Dynamic graphic bar prompt requires review")

    scope = f'.edsl-survey-item[data-question-name="{name}"] .edsl-numerical-question'
    rules = []
    if selector in ("TL", "TRight"):
        rules.append(f"{scope} {{ display: flex; flex-wrap: wrap; align-items: center; gap: 1rem; }}")
        rules.append(f"{scope} > .edsl-numerical-prompt {{ flex: 1 1 8rem; min-width: 0; }}")
        if selector == "TRight":
            rules.append(f"{scope} > .edsl-slider-control {{ order: -1; }}")

    # Preserve the media at its authored position. No network access at import.
    def image(match):
        if selector != "TA":
            from .group_rank import _picture_attributes

            attrs = {key.lower(): value for key, _, value in re.findall(
                r"""([\w:-]+)\s*=\s*(["'])(.*?)\2""", match[0], re.S
            )}
            spec = _picture_attributes(attrs)
            size = " ".join(f"{k}: {spec[k]}px;" for k in ("width", "height") if k in spec)
            if size:
                rules.append(f"{scope} .edsl-numerical-prompt img {{ {size} }}")
        source = re.search(r"""\ssrc\s*=\s*(["'])(.*?)\1""", match[0], re.I)
        if source and source[2].startswith("data:image/png;base64,"):
            encoded = source[2].split(",", 1)[1]
            raster = base64.b64decode(encoded, validate=True)
            if not raster.startswith(b"\x89PNG\r\n\x1a\n"):
                raise ValueError("Invalid inline PNG")
            key = "png_" + sha256(raster).hexdigest()[:16], ""
            store = FileStore(
                base64_string=encoded, mime_type="image/png", binary=True, suffix="png"
            )
            field = bind_graphic(key, store, fields, used)
            return "\n\n![]({{ scenario." + field + " }})\n\n"
        if not source or not re.fullmatch(
            r"https://[A-Za-z0-9.-]+\.qualtrics\.com/CP/Graphic\.php\?IM=IM_[A-Za-z0-9]+",
            source[2],
        ):
            raise ValueError("Unsupported graphic bar image")
        return "\n\n![](" + source[2] + ")\n\n"

    if len(re.findall(r"<img\b", prompt, re.I)) > 1:
        raise ValueError("Multiple graphic bar images require layout review")
    prompt = re.sub(r"<img\b[^>]*>", image, prompt, flags=re.I)
    if re.search(r"<(?:img|iframe|video|audio|object|embed)\b", prompt, re.I):
        raise ValueError("Unsupported graphic bar media")
    label = display(prompt)
    hide_prompt = not label and appearance != "bar" and bool(re.fullmatch(
        r"(?:\s|&nbsp;?|</?(?:p|b|strong|span|div)(?: style=\"[^\"]*\")?>)+",
        prompt, re.I,
    ))
    if hide_prompt:
        label = f"Select a value from {low} to {high} on the {appearance.replace('_', ' ')}."
    item = QuestionNumerical(
        question_name=name,
        question_text=label,
        min_value=low,
        max_value=high,
        max_decimal_places=0,
    )
    fmt = dict(
        type="slider",
        min=low,
        max=high,
        step=1,
        grid_intervals=high - low,
        appearance=appearance,
    )
    if hide_prompt:
        fmt["show_prompt"] = False
    if rules:
        message_css[name] = "\n".join(rules)
    return item, {
        "format": fmt,
        "optional": not bool(
            question.validation and question.validation.force_response
        ),
    }
