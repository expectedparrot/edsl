"""Map Qualtrics sliders and graphic ratings to Humanize range controls."""

from dataclasses import replace
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import re

from .choices import all_choice_bank, simple_order, static_row_layout

from .questions import display
from .prompt_content import styled_prompt


def slider_pictures(text):
    """Keep passive image layout separate from the reusable raster binding."""
    rules = []
    tags = list(re.finditer(r"<img\b[^>]*>", text, re.I))
    for index, tag in enumerate(tags, 1):
        styles = re.findall(r'\sstyle="([^"]*)"', tag[0], re.I)
        if len(styles) > 1:
            return text, []
        css = []
        for declaration in styles[0].replace("&quot;", '"').split(";") if styles else ():
            part = declaration.strip().lower()
            if not part:
                continue
            if re.fullmatch(r"(?:width|height):\s*[1-9][0-9]{0,3}px", part):
                css.append(part)
            elif re.fullmatch(r"float:\s*(?:left|right)|opacity:\s*(?:0?\.[0-9]{1,3}|1)", part):
                css.append(part)
            elif part not in {
                "box-sizing: border-box", "border: 0px", "border-width: 0px",
                "border-style: solid", "vertical-align: middle", "cursor: default",
            } and not re.fullmatch(r'font-family:\s*[a-z0-9 ,"-]+', part):
                return text, []
        if css:
            css.append("max-width: 100%")
            rules.append(
                f".edsl-question-image:nth-of-type({index}) {{ " + "; ".join(css) + "; }"
            )
    for tag in reversed(tags):
        stripped = re.sub(r'\sstyle="[^"]*"', "", tag[0], flags=re.I)
        text = text[:tag.start()] + stripped + text[tag.end():]
    return text, rules


def _archived_slider_bank(question, raw, questions, definitions):
    """Recover all labels only when neither source nor target can filter the pool."""
    dynamic = raw.get("DynamicChoices")
    if not isinstance(dynamic, dict):
        return None
    displayed = re.fullmatch(r"q://([^/{}]+)/ChoiceGroup/DisplayedChoices", str(dynamic.get("Locator")))
    if displayed:
        source = definitions.get(displayed[1], {})
        if (
            source.get("QuestionType") != "Slider"
            or source.get("Selector") != "HSLIDER"
            or any(source.get(k) for k in ("DisplayLogic", "InPageDisplayLogic", "QuestionJS",
                                           "ChoiceDisplayLogic", "DynamicChoicesData", "ChoiceGroups"))
        ):
            return None
        raw = dict(raw, DynamicChoices=dict(
            dynamic, Locator=f"q://{displayed[1]}/ChoiceGroup/AllChoices?displayLogic=0"
        ))
    bank = all_choice_bank(question, dict(raw, Randomization=None), questions, definitions, slider=True)
    if not bank:
        return None
    parent, choices = bank
    if displayed:
        layout = static_row_layout(questions[parent], source) if source.get("Randomization") else None
        if source.get("Randomization") and (layout is None or len(layout[0]) != len(choices)):
            return None
    if raw.get("Randomization") and not simple_order(raw["Randomization"], "None"):
        # The advanced pool can refer to positions, not the original IDs.
        # Prove a full permutation before rebinding to inherited x-prefixed IDs.
        ids = [str(i) for i in range(1, len(choices) + 1)]
        positional = replace(question, choices=[replace(c, id=k) for c, k in zip(choices, ids)])
        local = dict(raw, DynamicChoices=None, ChoiceOrder=ids,
                     Choices={k: {"Display": c.text} for k, c in zip(ids, choices)})
        advanced = raw["Randomization"].get("Advanced") if isinstance(raw["Randomization"], dict) else None
        if advanced and (
            not isinstance(advanced, dict) or not isinstance(advanced.get("FixedOrder"), (list, dict))
            or len(advanced["FixedOrder"]) != len(ids)
        ):
            return None
        if set(slider_row_pool(positional, local) or ()) != set(ids):
            return None
    return bank


def carried_slider_rows(question, raw, questions, definitions, *, archived, slider_group=None):
    """Copy the source labels. A verified draw can separately gate their visibility."""
    if raw.get("Selector") not in ("HSLIDER", "HBAR"):
        return None
    bank = all_choice_bank(question, raw, questions, definitions, slider=True, slider_group=slider_group)
    if not bank and archived and not slider_group:
        bank = _archived_slider_bank(question, raw, questions, definitions)
    if not bank:
        return None
    source, choices = bank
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
    return source, [replace(c, id="x" + c.id, recode=None, export_tag=None) for c in choices], sorted(fields)


_ROW_FIELD = re.compile(r"\$\{e://Field/([a-zA-Z_][a-zA-Z_0-9]*)\}")


def archived_slider_label(choice):
    return replace(choice, text=_ROW_FIELD.sub(
        lambda m: "{{ scenario[" + repr(m[1]) + "] | verbatim }}", choice.text
    ))


_CAPTION_PIPE = re.compile(
    r"\$\{(?:e://Field/([a-zA-Z_][a-zA-Z_0-9]*)|q://(QID[0-9]+)/ChoiceTextEntryValue)\}"
)
_SLOT = re.compile(r"QsfScaleSlot([0-9]+)Z")


def bind_scale_text(captions, compiler, answers, archived):
    """Compile only whole, proven references. Keep templates out of the HTML parser."""
    from html import unescape
    from .piping import NumericalEntry, pipe_text

    slots = []

    def slot(match):
        key, qid = match.groups()
        if qid and archived:
            # The archive has no submitted answers. Require an explicit
            # input for the original text instead of borrowing a live visit.
            raw = compiler.raw.get(qid, {})
            if (
                qid in compiler.duplicate_qids or raw.get("QuestionType") != "TE"
                or raw.get("Selector") != "SL" or raw.get("QuestionJS")
                or f"qsf_{qid}_entry" in compiler.writers
            ):
                raise ValueError("Unknown archived entry")
            value = "{{ scenario.qsf_" + qid + "_entry | verbatim }}"
        elif qid:
            source = answers.get((qid, "ChoiceTextEntryValue", None))
            if not isinstance(source, (NumericalEntry, str)):
                raise ValueError("Scale label needs a preceding submitted entry")
            value = pipe_text(match[0], answers, prompt=True)
            if not value.endswith(" | verbatim }}"):
                raise ValueError("Unresolved scale entry")
        elif archived:
            value = "{{ scenario[" + repr(key) + "] | verbatim }}"
        else:
            key = compiler.field_key(key)
            field = compiler.positioned_fields.get(key)
            if field and key not in compiler.stimulus_fields:
                value = (
                    "{{ (" + field + ".answer if " + field + " is defined and "
                    + field + ".answer is not none else '') | verbatim }}"
                )
            elif compiler.scenario_list and key in compiler.fields and key in compiler.scenario_list[0]:
                value = "{{ scenario[" + repr(key) + "] | verbatim }}"
            else:
                raise ValueError("Unbound slider field")
        slots.append(value)
        return f"QsfScaleSlot{len(slots) - 1}Z"

    masked = []
    for text in captions:
        if (
            not isinstance(text, str) or re.search(r"<[^>]*\$\{", text)
            or any(mark in unescape(text) for mark in ("QsfScaleSlot", "{{", "{%", "{#"))
        ):
            raise ValueError("Invalid dynamic caption")
        masked.append(_CAPTION_PIPE.sub(slot, text))
    return masked, slots


def caption_text(labels, slots):
    """Pair native text runs with the same passive HTML structure in Humanize."""
    used = []

    def restore(match):
        index = int(match[1])
        used.append(index)
        return slots[index]

    native = []
    for index, label in enumerate(labels):
        if isinstance(label, str):
            native.append(_SLOT.sub(restore, label))
            labels[index] = ""
            continue
        parts = []

        def visit(nodes):
            for i, node in enumerate(nodes):
                if isinstance(node, str):
                    parts.append(_SLOT.sub(restore, re.sub(r"[ \t\r\n]+", " ", node)))
                    nodes[i] = ""
                elif node["tag"] == "br":
                    parts.append("\n")
                else:
                    visit(node["children"])

        visit(label)
        native.append(parts)
    if used != list(range(len(slots))):
        raise ValueError("Unmatched slider caption slots")
    return native


def picture_scale(compiler, captions):
    """Bind picture-only ticks once, then reuse their scenario fields across all rows."""
    from .display_graphics import graphic_prompt

    fields = compiler.graphic_fields.copy()
    used = compiler.scenario_field_names | compiler.names
    pictures = {}
    for index, caption in enumerate(captions, start=1):
        if not re.search(r"<img\b", caption, re.I):
            continue
        body, nodes, rules, _ = graphic_prompt(
            caption.strip(), "tick", compiler.graphics, fields, used, passage=True,
            container=f".edsl-slider-caption-{index}",
        )
        if len(nodes) != 1 or not isinstance(nodes[0], dict) or nodes[0]["tag"] != "img":
            raise ValueError("Expected one raster for a picture tick")
        pictures[index] = body, nodes, rules
    return pictures, fields


def slider_labels(captions, name, pictures=None):
    labels, rules = [], []
    for index, caption in enumerate(captions, start=1):
        if not isinstance(caption, str) or any(mark in caption for mark in ("${", "{{", "{%", "{#")):
            raise ValueError("Dynamic slider label requires review")
        if pictures and index in pictures:
            _, nodes, css = pictures[index]
            labels.append(nodes)
            rules.append(css.replace('data-question-name="tick"', f'data-question-name="{name}"'))
            continue
        lines = re.split(r"<br\s*/?>", caption, flags=re.I)
        if any("<" in line for line in lines):
            nodes, css = styled_prompt(caption, name, caption_index=index)
            labels.append(nodes)
            rules.append(css)
        else:
            labels.append("\n".join(display(line) for line in lines))
    return labels, "\n".join(rules)


def slider_row_pool(q, raw, *, allow_hidden=False):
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
    if allow_hidden and len(slots) < len(ids):
        # static_row_layout has already proved that fixed, shuffled and
        # undisplayed IDs partition this bank. Keep hidden answer identities
        # in the survey, outside the permutation and permanently skipped.
        visible = set(slots)
        if (not visible - fixed or set(ids) != set(raw.get("Choices") or {})
                or not isinstance(raw.get("ChoiceOrder"), list)
                or list(map(str, raw["ChoiceOrder"])) != ids):
            return None
        ids = [cid for cid in ids if cid in visible]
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


def slider_settings(
    raw, question, items, message_css, *, row_pool=None, compiler=None, answers=None, archived=False,
):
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
        pictures = {}
        if compiler is not None and any(re.search(r"<img\b", str(c), re.I) for c in captions):
            if not all(isinstance(c, str) for c in captions) or any(
                item.question_name in compiler.message_prompts or "{{" in item.question_text for item in items
            ):
                return {}
            pictures, picture_fields = picture_scale(compiler, captions)
        slots = []
        if compiler is not None and not pictures and any("${" in str(c) for c in captions):
            captions, slots = bind_scale_text(captions, compiler, answers or {}, archived)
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
                fmt["labels"], rules = slider_labels(captions, item.question_name, pictures)
                if rules:
                    styles[item.question_name] = rules
            result[item.question_name] = {"format": fmt, "optional": not required}
        if slots:
            for item in items:
                item.scale_labels = caption_text(result[item.question_name]["format"]["labels"], slots)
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
        if pictures:
            # Humanize shows the files at the ticks. Native interviews
            # receive the same references in numeric label order.
            legend = "\n".join(
                pictures[i][0] if i in pictures else display(c)
                for i, c in enumerate(captions, start=1)
            )
            for item in items:
                result[item.question_name]["prompt_content"] = [item.question_text]
                item.question_text += "\n\n" + legend
            compiler.graphic_fields.update(picture_fields)
            columns = {field for field, _ in picture_fields.values()}
            compiler.scenario_field_names.update(columns)
            compiler.names.update(columns)
        message_css.update(styles)
        return result
    except (KeyError, TypeError, ValueError, InvalidOperation):
        return {}


def deleted_graphic_source(question, raw, questions, definitions, discarded, duplicates):
    """Keep conflicting editor settings alongside the deleted numerical control.

    The standalone bank uses the complete exported ticks. A graphic slider
    has a single answer. A retained choice link does not establish a second
    response axis, so keep its exact label bank separately for restoration.
    """
    ticks = raw.get("Choices")
    if (
        not isinstance(ticks, list) or len(ticks) != 11 or raw.get("Selector") != "TA"
        or raw.get("Direction") not in (None, "horizontal")
        or raw.get("DynamicChoicesData") or raw.get("DynamicAnswers")
    ):
        return None
    if raw.get("Category") == "Bars" and raw.get("Scale") == "Bar9" and not raw.get("DynamicChoices"):
        return {"scale": "Bar9", "ticks": ticks}
    if (
        raw.get("Category") != "Gauges" or raw.get("Scale") != "TenGauge"
        or not raw.get("DynamicChoices")
    ):
        return None
    bank = all_choice_bank(question, dict(raw, Choices=None), questions, definitions, slider=True)
    if not bank:
        return None
    source, choices = bank
    if (
        source not in discarded or source in duplicates
        or definitions[source].get("QuestionType") != "Slider"
        or any(re.search(r"[{}]", _ROW_FIELD.sub("", c.text)) for c in choices)
    ):
        return None
    return {
        "scale": raw["Scale"], "ticks": ticks, "link": raw["DynamicChoices"],
        "source_id": source, "labels": {c.id: c.text for c in choices},
        "scenario_fields": sorted({k for c in choices for k in _ROW_FIELD.findall(c.text)}),
    }


def graphic_rating(raw, question, name, fields, used, message_css, *, answers=None, deleted_source=None):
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
    grades = None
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
    elif deleted_source and scale == "Bar9":
        low, high, appearance = 0, 10, "bar"
        ticks = choices
    elif (
        raw.get("Category") == "Bars" and scale == "Bar9Text_Legos"
        and direction == "vertical" and isinstance(choices, list) and len(choices) == 11
    ):
        low, high, appearance = 0, 10, "stacked_bar"
        ticks = choices
    elif (
        raw.get("Category") == "Gauges" and scale in ("GradingScale", "GradingScalePlusMinus")
        and isinstance(choices, dict) and direction in (None, "horizontal")
    ):
        grades = ["F", "D", "C", "B", "A"]
        if scale == "GradingScalePlusMinus":
            grades = ["F"] + [letter + suffix for letter in "DCBA" for suffix in ("-", "", "+")]
        low, high, appearance = 1, len(grades), "slider"
        if len(choices) != high:
            raise ValueError("Grade scale has the wrong number of codes")
        ticks = [choices.get(str(i)) for i in range(low, high + 1)]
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
        from .piping import pipe_text

        source = raw.get("QuestionText")
        if (
            not answers or not isinstance(source, str) or "${" in prompt
            or any(marker in source for marker in ("{{", "{%", "{#"))
            or re.search(r"<[^>]*\$\{", source)
            or pipe_text(source, answers, prompt=True) != prompt
        ):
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
    if grades:
        item.scale_labels = grades
        fmt.update(labels=grades, use_value_labels=True)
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
