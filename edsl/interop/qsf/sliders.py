"""Map horizontal Qualtrics slider rows to Humanize range controls."""

from decimal import Decimal, InvalidOperation
import re

from .choices import simple_order, static_row_layout

from .questions import display
from .prompt_content import styled_prompt


def slider_labels(captions, name):
    labels, rules = [], []
    for index, caption in enumerate(captions, start=1):
        if not isinstance(caption, str) or any(mark in caption for mark in ("${", "{{", "{%", "{#")):
            raise ValueError("Dynamic slider label requires review")
        lines = re.split(r"<br\s*/?>", caption, flags=re.I)
        if any("<" in line for line in lines):
            nodes, css = styled_prompt(caption, name, container=f".edsl-slider-caption-{index}")
            labels.append(nodes)
            rules.append(css)
        else:
            labels.append("\n".join(display(line) for line in lines))
    return labels, "\n".join(rules)


def slider_row_pool(q, raw):
    """Return the row IDs that may trade slots in this expanded question."""
    if (
        raw.get("Selector") not in ("HSLIDER", "HBAR")
        or len(q.choices) < 2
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


def slider_settings(raw, question, items, message_css, *, row_pool=None):
    if (
        raw.get("Selector") not in ("HSLIDER", "HBAR")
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
    if config.get("NotApplicable"):
        return {}
    labels = raw.get("Labels") or {}
    if not isinstance(labels, dict):
        return {}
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
        # A rounded display grid can have irregular increments in the export.
        if step % unit or (high - low) % step or (step != unit and low % unit):
            return {}
        base = dict(type="slider", min=float(low), max=float(high), step=float(step))
        if raw["Selector"] == "HBAR":
            base["appearance"] = "bar"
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
        # The respondent control starts at min when the entire position map is
        # absent. A present map missing this row takes a different renderer path.
        positions = config.get("SliderStartPositions") if config.get("CustomStart") else None
        result, styles = {}, {}
        for choice, item in zip(question.choices, items):
            fmt = base.copy()
            if positions is not None:
                start = Decimal(str(positions[choice.id]))
                position = low + (high - low) * start
                if not 0 <= start <= 1:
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
                if positions is not None and abs(position - value) > step / 2:
                    return {}
                fmt["default_value"] = float(value)
            if captions:
                fmt["labels"], rules = slider_labels(captions, item.question_name)
                if rules:
                    styles[item.question_name] = rules
            result[item.question_name] = {"format": fmt, "optional": not required}
        for item in items:
            item.max_decimal_places = decimals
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
